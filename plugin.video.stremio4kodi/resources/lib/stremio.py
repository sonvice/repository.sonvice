# -*- coding: utf-8 -*-
"""
StremioClient — HTTP client for Stremio addon protocol.
v3.2: Fixed streaming platform duplication (group movie+series catalogs).
      Removed livetv methods (replaced by AceStream module).
"""
import re
import time
from urllib.parse import quote

from resources.lib.cache import CacheDB
from resources.lib.config import Config
from resources.lib.fanout import collect_bounded
from resources.lib.logger import log
from resources.lib.textutil import safe_url_for_log

USER_AGENT = "plugin.video.stremio4kodi"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_AUTHORITATIVE_HTTP_FAIL = object()
_NON_RETRYABLE_STATUS = (400, 401, 403, 404, 405, 410, 422, 451)

try:
    import requests
except ImportError:
    requests = None


class StremioClient:
    def __init__(self):
        self.cache = CacheDB()

    @staticmethod
    def _resolve_addon_url(addon_url):
        if "tmdb-addon" in addon_url and "%7B" not in addon_url and "{" not in addon_url:
            lang = Config.language() or "es"
            lang_map = {"es": "es-ES", "en": "en-US", "fr": "fr-FR",
                        "de": "de-DE", "it": "it-IT", "pt": "pt-BR"}
            lang_code = lang_map.get(lang, f"{lang}-{lang.upper()}")
            import json as jsonlib
            from urllib.parse import quote as urlquote
            config = jsonlib.dumps({"language": lang_code}, separators=(',', ':'))
            addon_url = f"{addon_url}/{urlquote(config)}"
        return addon_url

    def _get(self, url, timeout=None):
        total_timeout = max(1.0, float(timeout or Config.stremio_timeout()))
        deadline = time.monotonic() + total_timeout

        data = self._get_urllib(url, min(total_timeout, 6.5))
        if data is _AUTHORITATIVE_HTTP_FAIL:
            return None
        if data is not None:
            return data

        rem = deadline - time.monotonic()
        if rem < 1.5:
            return None

        data = self._get_requests(url, rem)
        if data is _AUTHORITATIVE_HTTP_FAIL:
            return None
        if data is not None:
            return data

        rem = deadline - time.monotonic()
        if rem < 1.5:
            return None

        data = self._get_curl(url, rem)
        if data is not None:
            return data
        return None

    def _get_urllib(self, url, timeout):
        import json as jsonlib
        import urllib.error
        try:
            import urllib.request
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                chunks = []
                total = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        raise ValueError("Response exceeded 8 MiB cap")
                    chunks.append(chunk)
                text = b"".join(chunks).decode("utf-8", errors="replace").strip()
            if not text or text[0] not in ("{", "["):
                return None
            return jsonlib.loads(text)
        except urllib.error.HTTPError as he:
            if he.code in _NON_RETRYABLE_STATUS:
                return _AUTHORITATIVE_HTTP_FAIL
            log(f"urllib HTTP {he.code} [{safe_url_for_log(url)}]", level="debug")
        except Exception as e:
            log(f"urllib error [{safe_url_for_log(url)}]: {type(e).__name__}", level="debug")
        return None

    def _get_requests(self, url, timeout):
        import json as jsonlib
        if not requests:
            return None
        try:
            with requests.get(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                },
                timeout=(min(2.5, timeout), timeout),
                stream=True,
            ) as resp:
                if resp.status_code in _NON_RETRYABLE_STATUS:
                    return _AUTHORITATIVE_HTTP_FAIL
                resp.raise_for_status()
                chunks = []
                total = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        raise ValueError("Response exceeded 8 MiB cap")
                    chunks.append(chunk)
                text = b"".join(chunks).decode("utf-8", errors="replace").strip()
            if not text or text[0] not in ("{", "["):
                return None
            return jsonlib.loads(text)
        except Exception as e:
            log(f"requests error [{safe_url_for_log(url)}]: {type(e).__name__}", level="debug")
        return None

    def _get_curl(self, url, timeout):
        import json as jsonlib
        try:
            import subprocess
            max_t = max(2, int(round(timeout)))
            result = subprocess.run(
                [
                    "curl", "-sL", "--connect-timeout", str(min(4, max_t)),
                    "--max-time", str(max_t),
                    "-H", f"User-Agent: {USER_AGENT}",
                    "-H", "Accept: application/json",
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=max_t + 1,
            )
            text = (result.stdout or "").strip()
            if not text or len(text) > MAX_RESPONSE_BYTES or text[0] not in ("{", "["):
                return None
            return jsonlib.loads(text)
        except FileNotFoundError:
            pass
        except Exception as e:
            log(f"curl error [{safe_url_for_log(url)}]: {type(e).__name__}", level="debug")
        return None

    # ── Manifest ───────────────────────────────────────────
    def get_manifest(self, addon_url):
        addon_url = self._resolve_addon_url(addon_url)
        clean_url = str(addon_url).strip()
        if clean_url.endswith("/manifest.json"):
            manifest_req_url = clean_url
            base_url = clean_url[:-len("/manifest.json")].rstrip("/")
        else:
            base_url = clean_url.rstrip("/")
            manifest_req_url = f"{base_url}/manifest.json"

        cache_key = f"manifest:{base_url}"
        cached = self.cache.get(cache_key)
        if isinstance(cached, dict):
            if cached.get("_dead"):
                return None
            return cached
        data = self._get(manifest_req_url, timeout=min(5.0, float(Config.stremio_timeout())))
        if isinstance(data, dict) and data:
            data["_resolved_url"] = base_url
            self.cache.set(cache_key, data, ttl=86400)
            return data
        self.cache.set(cache_key, {"_dead": True}, ttl=180)
        return None

    def get_all_manifests(self):
        manifests = {}
        urls = Config.stremio_addon_urls()

        def _fetch_manifest(url):
            m = self.get_manifest(url)
            if not m:
                return None
            resolved = m.get("_resolved_url", self._resolve_addon_url(url))
            return resolved, m

        if Config.stremio_parallel() and len(urls) > 1:
            pairs = collect_bounded(
                _fetch_manifest,
                urls,
                max_workers=min(len(urls), 5),
                on_error=lambda u, exc: log(f"Error fetching manifest for {safe_url_for_log(u)}: {exc}", level="error"),
            )
            for pair in pairs:
                if pair:
                    resolved, m = pair
                    manifests[resolved] = m
        else:
            for url in urls:
                pair = _fetch_manifest(url)
                if pair:
                    resolved, m = pair
                    manifests[resolved] = m
        return manifests

    @staticmethod
    def _is_error_meta(item):
        if not isinstance(item, dict):
            return False
        iid = str(item.get("id") or "")
        return iid.startswith("aiostreamserror.")

    # ── Catalogs ───────────────────────────────────────────
    def get_catalog(self, addon_url, media_type, catalog_id, extra=""):
        extra_path = f"/{extra}" if extra else ""
        url = f"{addon_url}/catalog/{media_type}/{catalog_id}{extra_path}.json"

        cache_key = f"catalog:{url}"
        if Config.cache_enabled():
            cached = self.cache.get(cache_key)
            if cached is not None:
                return cached

        data = self._get(url)
        raw_items = data.get("metas", []) if isinstance(data, dict) else []
        items = [it for it in raw_items if not self._is_error_meta(it)]

        if Config.cache_enabled() and items:
            self.cache.set(cache_key, items)
        return items

    def get_catalogs_for_type(self, media_type):
        catalogs = []
        manifests = self.get_all_manifests()
        for addon_url, manifest in manifests.items():
            for cat in manifest.get("catalogs", []):
                if cat.get("type") == media_type:
                    catalogs.append({
                        "addon_url": addon_url,
                        "addon_name": manifest.get("name", "Unknown"),
                        "catalog_id": cat["id"],
                        "name": cat.get("name", cat["id"]),
                        "extra_supported": cat.get("extraSupported", []),
                        "extra_required": cat.get("extraRequired", []),
                        "genres": cat.get("extra", [{}])[0].get("options", [])
                            if cat.get("extra") else [],
                    })
        return catalogs

    # ── Genres ─────────────────────────────────────────────
    def get_genres(self, media_type):
        all_genres = set()
        catalogs = self.get_catalogs_for_type(media_type)
        for cat in catalogs:
            extras = cat.get("extra_supported", [])
            if "genre" in extras:
                for g in cat.get("genres", []):
                    all_genres.add(g)
        if not all_genres:
            all_genres = {
                "Action", "Adventure", "Animation", "Comedy", "Crime",
                "Documentary", "Drama", "Family", "Fantasy", "History",
                "Horror", "Music", "Mystery", "Romance", "Science Fiction",
                "Thriller", "War", "Western",
            }
        return sorted(all_genres)

    def get_catalog_by_genre(self, media_type, genre):
        all_items = {}
        catalogs = self.get_catalogs_for_type(media_type)
        for cat in catalogs:
            if "genre" in cat.get("extra_supported", []):
                encoded = quote(genre)
                items = self.get_catalog(
                    cat["addon_url"], media_type, cat["catalog_id"],
                    extra=f"genre={encoded}",
                )
                for item in items:
                    iid = item.get("imdb_id") or item.get("id", "")
                    if iid and iid not in all_items:
                        all_items[iid] = item
        return list(all_items.values())

    # ── Search ─────────────────────────────────────────────
    def search(self, query, media_type="movie"):
        results = {}
        urls = Config.stremio_addon_urls()

        def _search_addon(addon_url):
            manifest = self.get_manifest(addon_url)
            if not manifest:
                return []
            resolved_url = manifest.get("_resolved_url", self._resolve_addon_url(addon_url))
            items = []
            for cat in manifest.get("catalogs", []):
                if cat.get("type") != media_type:
                    continue
                extras = cat.get("extraSupported", [])
                if "search" not in extras:
                    continue
                encoded_q = quote(query)
                url = (f"{resolved_url}/catalog/{media_type}/"
                       f"{cat['id']}/search={encoded_q}.json")
                data = self._get(url)
                if data:
                    items.extend(data.get("metas", []))
            return items

        if Config.stremio_parallel() and len(urls) > 1:
            batches = collect_bounded(
                _search_addon,
                urls,
                max_workers=min(len(urls), 4),
                on_error=lambda _u, exc: log(f"Search error: {exc}", level="error"),
            )
            for batch in batches:
                for item in batch:
                    if self._is_error_meta(item):
                        continue
                    imdb = item.get("imdb_id") or item.get("id", "")
                    if imdb and imdb not in results:
                        results[imdb] = item
        else:
            for url in urls:
                for item in _search_addon(url):
                    if self._is_error_meta(item):
                        continue
                    imdb = item.get("imdb_id") or item.get("id", "")
                    if imdb and imdb not in results:
                        results[imdb] = item

        return list(results.values())

    # ── Metadata ───────────────────────────────────────────
    def get_meta(self, media_type, imdb_id):
        cache_key = f"meta:{media_type}:{imdb_id}"
        if Config.cache_enabled():
            cached = self.cache.get(cache_key)
            if cached:
                return cached

        best_meta = None
        best_priority = -1

        def _fetch_meta(addon_url):
            manifest = self.get_manifest(addon_url)
            if not manifest:
                return None
            types = manifest.get("types", [])
            resources = [r if isinstance(r, str) else r.get("name", "")
                         for r in manifest.get("resources", [])]
            if media_type not in types or "meta" not in resources:
                return None
            resolved_url = manifest.get("_resolved_url", self._resolve_addon_url(addon_url))
            url = f"{resolved_url}/meta/{media_type}/{imdb_id}.json"
            data = self._get(url, timeout=min(5.5, float(Config.stremio_timeout())))
            if data and "meta" in data:
                meta = data["meta"]
                priority = 0
                addon_name = manifest.get("name", "").lower()
                addon_id = manifest.get("id", "").lower()
                if "tmdb" in addon_name or "tmdb" in addon_id:
                    priority = 10
                    if "es" in resolved_url.lower() or "es-es" in resolved_url.lower():
                        priority = 20
                elif "cinemeta" in addon_name or "cinemeta" in addon_id:
                    priority = 5
                return priority, meta
            return None

        urls = Config.stremio_addon_urls()
        if Config.stremio_parallel() and len(urls) > 1:
            candidates = collect_bounded(
                _fetch_meta,
                urls,
                max_workers=min(len(urls), 5),
                on_error=lambda _u, exc: log(f"Meta fetch error: {exc}", level="debug"),
            )
            for item in candidates:
                if item and item[0] > best_priority:
                    best_priority, best_meta = item
        else:
            for addon_url in urls:
                item = _fetch_meta(addon_url)
                if item and item[0] > best_priority:
                    best_priority, best_meta = item
                    if best_priority >= 20:
                        break

        if best_meta and Config.cache_enabled():
            self.cache.set(cache_key, best_meta)
        return best_meta

    # ── Streams ────────────────────────────────────────────
    def get_streams(self, media_type, imdb_id):
        cache_key = f"streams:{media_type}:{imdb_id}"
        if Config.cache_enabled():
            cached = self.cache.get(cache_key)
            if cached:
                return cached

        all_streams = []

        stream_timeout = min(6.5, float(Config.stremio_timeout()))

        def _fetch(addon_url):
            manifest = self.get_manifest(addon_url)
            if not manifest:
                return []
            resources = [r if isinstance(r, str) else r.get("name", "")
                         for r in manifest.get("resources", [])]
            if "stream" not in resources:
                return []
            resolved_url = manifest.get("_resolved_url", self._resolve_addon_url(addon_url))
            url = f"{resolved_url}/stream/{media_type}/{imdb_id}.json"
            data = self._get(url, timeout=stream_timeout)
            if data:
                streams = data.get("streams", [])
                name = manifest.get("name", "Unknown")
                from resources.lib.rtn import RTN
                for s in streams:
                    s["_addon"] = name
                    RTN.normalize_stream(s)
                return streams
            return []

        urls = Config.stremio_addon_urls()
        if Config.stremio_parallel() and len(urls) > 1:
            batches = collect_bounded(
                _fetch,
                urls,
                max_workers=min(len(urls), 6),
                on_error=lambda _u, exc: log(f"Stream fetch error: {exc}", level="error"),
            )
            for batch in batches:
                all_streams.extend(batch)
        else:
            for url in urls:
                all_streams.extend(_fetch(url))

        if Config.cache_enabled() and all_streams:
            self.cache.set(cache_key, all_streams, ttl=1800)

        return all_streams

    # ══════════════════════════════════════════════════════
    #  UTILITY — dedup, extra manifests, subtitles
    # ══════════════════════════════════════════════════════

    @staticmethod
    def dedup_items(items):
        if not items:
            return []
        try:
            seen = set()
            unique = []
            for item in items:
                tmdb_id = str(item.get("tmdb_id", "")).strip()
                imdb_id = str(item.get("imdb_id", "")).strip()
                item_id = str(item.get("id", "")).strip()
                title = str(item.get("title") or item.get("name") or "").strip().lower()
                year = str(item.get("year") or item.get("releaseInfo") or "").strip()

                sig = None
                if tmdb_id:
                    sig = f"tmdb:{tmdb_id}"
                elif imdb_id:
                    sig = f"imdb:{imdb_id}"
                elif item_id:
                    sig = f"id:{item_id}"
                elif title:
                    sig = f"title:{title}:{year}"

                if not sig:
                    unique.append(item)
                    continue

                if sig in seen:
                    continue

                seen.add(sig)
                unique.append(item)
            return unique
        except Exception:
            return items

    def _get_extra_manifest(self, url):
        try:
            clean_url = str(url).strip()
            if clean_url.endswith("/manifest.json"):
                manifest_req_url = clean_url
                base_url = clean_url[:-len("/manifest.json")].rstrip("/")
            else:
                base_url = clean_url.rstrip("/")
                manifest_req_url = f"{base_url}/manifest.json"

            cache_key = f"manifest:{base_url}"
            cached = self.cache.get(cache_key)
            if cached:
                return cached
            data = self._get(manifest_req_url)
            if data:
                data["_resolved_url"] = base_url
                self.cache.set(cache_key, data, ttl=86400)
            return data
        except Exception as e:
            log(f"Extra manifest error: {e}", level="debug")
            return None

    # ══════════════════════════════════════════════════════
    #  v3.2 FIX: Streaming Platforms — grouped by name
    #  Before: showed "Netflix" twice (movies + series).
    #  Now: groups catalogs by base name, user picks type after.
    # ══════════════════════════════════════════════════════
    def get_streaming_platforms(self):
        """Get streaming platforms, grouped by name to avoid duplicates.
        Returns list: {name, catalogs: [{type, catalog_id, addon_url}]}
        """
        try:
            if not Config.streaming_catalogs_enabled():
                return []
            url = Config.streaming_catalogs_url()
            manifest = self._get_extra_manifest(url)
            if not manifest:
                return []

            resolved = manifest.get("_resolved_url", url)

            # Group catalogs by a "base name" — strip type suffixes
            from collections import OrderedDict
            grouped = OrderedDict()

            for cat in manifest.get("catalogs", []):
                cat_name = cat.get("name", cat["id"])
                cat_type = cat.get("type", "movie")
                cat_id = cat["id"]

                # Normalize platform name: remove trailing type hints
                base_name = cat_name
                # Some catalogs have names like "Netflix - Movies", "Netflix - Series"
                for suffix in (" - Movies", " - Series", " - Peliculas",
                               " - Movie", " - Serie", " Movies", " Series"):
                    if base_name.endswith(suffix):
                        base_name = base_name[:-len(suffix)].strip()
                        break

                if base_name not in grouped:
                    grouped[base_name] = {
                        "name": base_name,
                        "catalogs": [],
                    }
                grouped[base_name]["catalogs"].append({
                    "type": cat_type,
                    "catalog_id": cat_id,
                    "addon_url": resolved,
                    "full_name": cat_name,
                })

            return list(grouped.values())
        except Exception as e:
            log(f"Streaming platforms error: {e}", level="debug")
            return []

    def get_subtitles(self, media_type, imdb_id):
        try:
            if not Config.subs_enabled():
                return []
            subs_url = Config.subs_addon_url()
            url = f"{subs_url}/subtitles/{media_type}/{imdb_id}.json"
            data = self._get(url, timeout=8)
            subs = data.get("subtitles", []) if data else []
            pref_lang = Config.subs_language()
            if pref_lang and subs:
                lang_subs = [s for s in subs if s.get("lang", "").startswith(pref_lang)]
                if lang_subs:
                    subs = lang_subs
            return subs
        except Exception as e:
            log(f"Subtitles error: {e}", level="debug")
            return []
