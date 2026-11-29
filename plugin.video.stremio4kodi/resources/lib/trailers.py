# -*- coding: utf-8 -*-
"""
TrailerClient — Direct 1080p MP4 / HLS video trailer resolver (zero API keys, zero YouTube requirement).

Primary source:
  IMDb GraphQL (`primaryVideos` -> `playbackURLs`), returning progressive 1080p/720p `.mp4`
  and `.m3u8` streams hosted directly on IMDb's CDN, playable natively by Kodi VideoPlayer
  without requiring `plugin.video.youtube` or external accounts.

Fallback source:
  TMDB `/3/{movie|tv}/{id}/videos` when IMDb has no direct video AND a compatible Kodi
  YouTube player (`plugin.video.youtube` or `plugin.video.tubed`) is enabled.
"""
import json
from typing import List, Optional
import urllib.request

from resources.lib import compat
from resources.lib.cache import CacheDB
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.textutil import clean_text, safe_url_for_log

IMDB_GRAPHQL_URL = "https://api.graphql.imdb.com/"
MAX_GRAPHQL_BYTES = 2 * 1024 * 1024
# CloudFront signed URLs expire after several hours; 30-min cache keeps repeat clicks instant & fresh
IMDB_TRAILER_TTL = 1800

_IMDB_PRIMARY_VIDEOS_QUERY = (
    "query($id: ID!) { "
    "title(id: $id) { "
    "primaryVideos(first: 8) { "
    "edges { node { "
    "id "
    "name { value } "
    "contentType { displayName { value } } "
    "runtime { value } "
    "thumbnail { url } "
    "playbackURLs { displayName { value } url videoMimeType } "
    "} } } } }"
)

_TYPE_PRIORITY = {
    "trailer": 0,
    "teaser": 1,
    "clip": 2,
    "featurette": 3,
}

_QUALITY_PRIORITY = {
    "1080p": 0,
    "720p": 1,
    "480p": 2,
    "sd": 3,
    "360p": 4,
    "240p": 5,
    "auto": 6,
}


def _pick_best_playback(playback_urls: list) -> Optional[dict]:
    """Choose best progressive MP4 first (1080p > 720p > 480p > SD), else HLS M3U8."""
    candidates = []
    for entry in playback_urls or []:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url.startswith(("https://", "http://")):
            continue
        q_raw = str((entry.get("displayName") or {}).get("value") or "").strip()
        mime_raw = str(entry.get("videoMimeType") or "").strip().upper()
        is_mp4 = mime_raw == "MP4" or ".mp4" in url.lower().split("?")[0]
        mime_rank = 0 if is_mp4 else (1 if mime_raw in ("M3U8", "HLS") else 2)
        q_rank = _QUALITY_PRIORITY.get(q_raw.lower(), 5)
        candidates.append((mime_rank, q_rank, q_raw or mime_raw or "HD", mime_raw or "MP4", url))

    if not candidates:
        return None
    candidates.sort(key=lambda t: (t[0], t[1]))
    _mr, _qr, quality, mime, best_url = candidates[0]
    return {"url": best_url, "quality": quality, "mime": mime}


class TrailerClient:
    def __init__(self, cache: Optional[CacheDB] = None):
        self.cache = cache or CacheDB()

    def fetch_imdb_trailers(self, imdb_id: str, timeout: float = 7.0) -> List[dict]:
        """Resolve direct progressive MP4/HLS trailers from IMDb for a `tt...` identifier."""
        clean_tt = str(imdb_id or "").split(":")[0].strip()
        if not clean_tt.startswith("tt"):
            return []

        cache_key = f"trailers:imdb:v1:{clean_tt}"
        if Config.cache_enabled():
            cached = self.cache.get(cache_key)
            if isinstance(cached, dict) and isinstance(cached.get("items"), list):
                return cached["items"]

        payload = json.dumps({
            "query": _IMDB_PRIMARY_VIDEOS_QUERY,
            "variables": {"id": clean_tt},
        }).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": "https://www.imdb.com",
            "Referer": "https://www.imdb.com/",
            "x-imdb-client-name": "imdb-web-next",
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
        }

        data = None
        try:
            req = urllib.request.Request(IMDB_GRAPHQL_URL, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=max(2.0, float(timeout))) as resp:
                raw = resp.read(MAX_GRAPHQL_BYTES + 1)
                if len(raw) > MAX_GRAPHQL_BYTES:
                    raise ValueError("IMDb GraphQL trailer payload exceeded cap")
                data = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception as exc:
            log(f"IMDb trailer lookup notice [{clean_tt}]: {type(exc).__name__}", level="debug")
            return []

        edges = (
            (((data or {}).get("data") or {}).get("title") or {}).get("primaryVideos") or {}
        ).get("edges") or []

        parsed = []
        for idx, edge in enumerate(edges):
            node = (edge or {}).get("node") if isinstance(edge, dict) else None
            if not isinstance(node, dict):
                continue
            best_pb = _pick_best_playback(node.get("playbackURLs") or [])
            if not best_pb:
                continue
            vid_id = str(node.get("id") or f"v{idx}")
            v_name = clean_text(str(((node.get("name") or {}).get("value")) or "Trailer"))
            c_type = clean_text(str((((node.get("contentType") or {}).get("displayName") or {}).get("value")) or "Trailer"))
            runtime_val = (node.get("runtime") or {}).get("value")
            try:
                duration = int(runtime_val) if runtime_val is not None else 0
            except (TypeError, ValueError):
                duration = 0
            thumb_url = str((node.get("thumbnail") or {}).get("url") or "")
            type_rank = _TYPE_PRIORITY.get(c_type.lower(), 9)
            q_rank = _QUALITY_PRIORITY.get(best_pb["quality"].lower(), 5)

            parsed.append((
                type_rank,
                q_rank,
                idx,
                {
                    "id": vid_id,
                    "title": v_name or c_type or "Trailer",
                    "type": c_type or "Trailer",
                    "quality": best_pb["quality"],
                    "mime": best_pb["mime"],
                    "url": best_pb["url"],
                    "thumb": thumb_url,
                    "duration": duration,
                    "source": "IMDb Direct",
                    "is_direct": True,
                },
            ))

        parsed.sort(key=lambda t: (t[0], t[1], t[2]))
        items = [t[3] for t in parsed]

        if Config.cache_enabled():
            self.cache.set(cache_key, {"items": items, "count": len(items)}, ttl=IMDB_TRAILER_TTL)
        return items

    @staticmethod
    def _youtube_plugin_url(yt_key: str) -> Optional[str]:
        if not yt_key:
            return None
        if compat.is_addon_enabled("plugin.video.tubed"):
            return f"plugin://plugin.video.tubed/?mode=play&video_id={yt_key}"
        if compat.is_addon_enabled("plugin.video.youtube"):
            return f"plugin://plugin.video.youtube/play/?video_id={yt_key}"
        return None

    def fetch_tmdb_trailers(self, tmdb_id: str, media_type: str = "movie", tmdb_client=None) -> List[dict]:
        """Fallback trailer lookup via TMDB `/videos` when a YouTube/Tubed player is enabled."""
        if not tmdb_id or tmdb_client is None:
            return []
        if not (compat.is_addon_enabled("plugin.video.tubed") or compat.is_addon_enabled("plugin.video.youtube")):
            return []

        tmdb_media = "movie" if media_type == "movie" else "tv"
        try:
            videos = tmdb_client.get_videos(tmdb_media, str(tmdb_id))
        except Exception as exc:
            log(f"TMDB trailer fallback notice: {exc}", level="debug")
            return []

        pref_lang = (Config.language() or "es").lower()[:2]
        ranked = []
        for idx, v in enumerate(videos or []):
            if not isinstance(v, dict):
                continue
            if str(v.get("site") or "").lower() != "youtube":
                continue
            key = str(v.get("key") or "").strip()
            play_url = self._youtube_plugin_url(key)
            if not play_url:
                continue
            v_type = str(v.get("type") or "Trailer")
            iso_lang = str(v.get("iso_639_1") or "").lower()
            lang_rank = 0 if iso_lang == pref_lang else (1 if iso_lang == "en" else 2)
            type_rank = _TYPE_PRIORITY.get(v_type.lower(), 8)
            official_rank = 0 if v.get("official") else 1
            ranked.append((
                type_rank,
                lang_rank,
                official_rank,
                idx,
                {
                    "id": key,
                    "title": clean_text(v.get("name") or v_type or "Trailer"),
                    "type": v_type,
                    "quality": f"{v.get('size', 1080)}p" if v.get("size") else "HD",
                    "mime": "YouTube",
                    "url": play_url,
                    "thumb": f"https://i.ytimg.com/vi/{key}/hqdefault.jpg",
                    "duration": 0,
                    "source": f"TMDB ({iso_lang.upper()})" if iso_lang else "TMDB",
                    "is_direct": False,
                },
            ))

        ranked.sort(key=lambda t: (t[0], t[1], t[2], t[3]))
        return [t[4] for t in ranked]

    def get_trailers(
        self,
        imdb_id: str = "",
        tmdb_id: str = "",
        media_type: str = "movie",
        tmdb_client=None,
    ) -> List[dict]:
        """Return ordered playable trailers, prioritizing zero-dependency direct MP4/HLS streams."""
        raw_imdb = str(imdb_id or "").strip()
        clean_tt = ""
        resolved_tmdb = str(tmdb_id or "").strip()

        if raw_imdb.startswith("tmdb:") and not resolved_tmdb:
            parts = raw_imdb.split(":")
            if len(parts) >= 2:
                resolved_tmdb = parts[1]
        elif raw_imdb.startswith("tt"):
            clean_tt = raw_imdb.split(":")[0]

        if not clean_tt and resolved_tmdb and tmdb_client is not None:
            try:
                tmdb_media = "movie" if media_type == "movie" else "tv"
                ext_tt = tmdb_client.get_external_ids(tmdb_media, resolved_tmdb)
                if ext_tt and str(ext_tt).startswith("tt"):
                    clean_tt = str(ext_tt).split(":")[0]
            except Exception as exc:
                log(f"TMDB external ID lookup for trailer failed: {exc}", level="debug")

        results = []
        if clean_tt:
            results.extend(self.fetch_imdb_trailers(clean_tt))

        if not results:
            if not resolved_tmdb and clean_tt and tmdb_client is not None:
                try:
                    found_tid, _ = tmdb_client.find_by_imdb_id(clean_tt)
                    if found_tid:
                        resolved_tmdb = str(found_tid)
                except Exception:
                    pass
            if resolved_tmdb and tmdb_client is not None:
                results.extend(self.fetch_tmdb_trailers(resolved_tmdb, media_type=media_type, tmdb_client=tmdb_client))

        if results:
            log(f"Resolved {len(results)} trailer(s), top={safe_url_for_log(results[0]['url'])}", level="info")
        return results

    def get_best_trailer(
        self,
        imdb_id: str = "",
        tmdb_id: str = "",
        media_type: str = "movie",
        tmdb_client=None,
    ) -> Optional[dict]:
        items = self.get_trailers(
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            media_type=media_type,
            tmdb_client=tmdb_client,
        )
        return items[0] if items else None
