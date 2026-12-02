# -*- coding: utf-8 -*-
"""
AceStream — Fetch, parse and play AceStream channels.
Supports JSON (hashes.json) and M3U (hashes_acestream.m3u) sources.
Playback via: Plexus, Horus, AceStream app (Android), or direct acestream://.
"""
import re
import json as jsonlib
import urllib.request
from collections import OrderedDict

from resources.lib.config import Config
from resources.lib.cache import CacheDB
from resources.lib.fanout import collect_bounded
from resources.lib.logger import log
from resources.lib.textutil import safe_url_for_log

USER_AGENT = "plugin.video.stremio4kodi"

try:
    import requests as _requests
except ImportError:
    _requests = None


class AceStreamClient:
    def __init__(self):
        self.cache = CacheDB()

    # ══════════════════════════════════════════════════════
    #  HTTP — same dual-method as StremioClient
    # ══════════════════════════════════════════════════════
    def _get_raw(self, url, timeout=15):
        """HTTP GET returning raw text (not JSON)."""
        text = self._get_raw_requests(url, timeout)
        if text is not None:
            return text
        text = self._get_raw_curl(url, timeout)
        if text is not None:
            return text
        return None

    def _get_raw_requests(self, url, timeout):
        if not _requests:
            return None
        try:
            resp = _requests.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=(timeout, timeout + 10),
            )
            resp.raise_for_status()
            return resp.text
        except ImportError:
            pass
        except Exception as e:
            log(f"AceStream requests error [{safe_url_for_log(url)}]: {type(e).__name__}", level="debug")
        return None

    def _get_raw_curl(self, url, timeout):
        try:
            import subprocess
            result = subprocess.run(
                ["curl", "-sL", "--connect-timeout", str(timeout),
                 "--max-time", str(timeout + 10),
                 "-H", f"User-Agent: {USER_AGENT}",
                 url],
                capture_output=True, text=True, timeout=timeout + 15,
            )
            return result.stdout if result.stdout else None
        except FileNotFoundError:
            log("curl not found", level="debug")
        except Exception as e:
            log(f"AceStream curl error [{safe_url_for_log(url)}]: {type(e).__name__}", level="debug")
        return None

    # ══════════════════════════════════════════════════════
    #  FETCH & PARSE — JSON or M3U
    # ══════════════════════════════════════════════════════
    def fetch_channels(self, force_refresh=False):
        """Fetch channels from configured AceStream URLs.
        Returns list of dicts: {title, hash, group, logo, tvg_id}
        Uses JSON endpoint as primary, M3U as fallback.
        """
        cache_key = "acestream:channels"
        if not force_refresh:
            cached = self.cache.get(cache_key)
            if cached:
                return cached

        urls = Config.acestream_urls()
        if not urls:
            log("No AceStream URLs configured", level="warning")
            return []

        def _fetch_one(url):
            candidates = [url]
            m = re.search(r"https?://([^.]+)\.ipns\.inbrowser\.link/(.*)", url)
            if m:
                ipns_hash, path = m.group(1), m.group(2)
                candidates = [
                    f"https://ipfs.filebase.io/ipns/{ipns_hash}/{path}",
                    f"https://cf-ipfs.com/ipns/{ipns_hash}/{path}",
                    url,
                ]
            else:
                m2 = re.search(r"https?://[^/]+/ipns/([^/]+)/(.*)", url)
                if m2 and "filebase.io" not in url:
                    ipns_hash, path = m2.group(1), m2.group(2)
                    candidates.append(f"https://ipfs.filebase.io/ipns/{ipns_hash}/{path}")

            for target_url in candidates:
                try:
                    raw = self._get_raw(target_url)
                    if not raw:
                        continue
                    raw = raw.strip()
                    if raw.startswith("{") or raw.startswith("["):
                        parsed = self._parse_json(raw)
                    elif raw.startswith("#EXTM3U"):
                        parsed = self._parse_m3u(raw)
                    else:
                        continue
                    if parsed:
                        log(f"AceStream: loaded {len(parsed)} channels from {safe_url_for_log(target_url)}", level="info")
                        return parsed
                except Exception as e:
                    log(f"AceStream fetch error [{safe_url_for_log(target_url)}]: {e}", level="debug")

            log(f"AceStream: could not load channels from {safe_url_for_log(url)}", level="warning")
            return []

        batches = collect_bounded(
            _fetch_one,
            urls,
            max_workers=min(5, len(urls)),
            on_error=lambda u, exc: log(f"Error executing fetch for {safe_url_for_log(u)}: {exc}", level="error"),
        )
        channels = []
        for batch in batches:
            channels.extend(batch)

        # Dedup by hash
        seen = set()
        unique = []
        for ch in channels:
            h = ch.get("hash", "")
            if h and h not in seen:
                seen.add(h)
                unique.append(ch)

        # Cache for configured TTL (default 30 minutes for live content)
        if unique:
            self.cache.set(cache_key, unique, ttl=Config.acestream_cache_ttl())

        return unique

    def _parse_json(self, raw):
        """Parse hashes.json format."""
        try:
            data = jsonlib.loads(raw)
            hashes = data.get("hashes", []) if isinstance(data, dict) else data
            channels = []
            for item in hashes:
                if not isinstance(item, dict):
                    continue
                h = item.get("hash", "").strip()
                if not h:
                    continue
                channels.append({
                    "title": item.get("title", "Canal desconocido"),
                    "hash": h,
                    "group": item.get("group", "Otros"),
                    "logo": item.get("logo", ""),
                    "tvg_id": item.get("tvg_id", ""),
                })
            return channels
        except Exception as e:
            log(f"AceStream JSON parse error: {e}", level="error")
            return []

    def _parse_m3u(self, raw):
        """Parse M3U format with acestream:// URLs."""
        channels = []
        lines = raw.split("\n")
        current_info = {}

        for line in lines:
            line = line.strip()
            if not line:
                continue

            if line.startswith("#EXTINF:"):
                # Parse: #EXTINF:-1 tvg-id="..." tvg-logo="..." group-title="...",Title
                current_info = {}

                # Extract tvg-id
                tvg_match = re.search(r'tvg-id="([^"]*)"', line)
                if tvg_match:
                    current_info["tvg_id"] = tvg_match.group(1)

                # Extract logo
                logo_match = re.search(r'tvg-logo="([^"]*)"', line)
                if logo_match:
                    current_info["logo"] = logo_match.group(1)

                # Extract group
                group_match = re.search(r'group-title="([^"]*)"', line)
                if group_match:
                    current_info["group"] = group_match.group(1)

                # Extract title (after last comma)
                comma_pos = line.rfind(",")
                if comma_pos >= 0:
                    current_info["title"] = line[comma_pos + 1:].strip()

            elif line.startswith("acestream://"):
                # Extract hash
                ace_hash = line.replace("acestream://", "").strip()
                if ace_hash and current_info:
                    channels.append({
                        "title": current_info.get("title", "Canal"),
                        "hash": ace_hash,
                        "group": current_info.get("group", "Otros"),
                        "logo": current_info.get("logo", ""),
                        "tvg_id": current_info.get("tvg_id", ""),
                    })
                current_info = {}

        return channels

    # ══════════════════════════════════════════════════════
    #  GROUPS — Organize channels by category
    # ══════════════════════════════════════════════════════
    def get_groups(self, channels=None):
        """Get ordered list of unique groups from channels."""
        if channels is None:
            channels = self.fetch_channels()
        groups = OrderedDict()
        for ch in channels:
            g = ch.get("group", "Otros")
            if g not in groups:
                groups[g] = {
                    "name": g,
                    "count": 0,
                    "logo": "",
                }
            groups[g]["count"] += 1
            # Use first logo found for the group
            if not groups[g]["logo"] and ch.get("logo"):
                groups[g]["logo"] = ch["logo"]
        return list(groups.values())

    def get_channels_by_group(self, group_name, channels=None):
        """Get channels filtered by group name."""
        if channels is None:
            channels = self.fetch_channels()
        return [ch for ch in channels if ch.get("group", "Otros") == group_name]

    # ══════════════════════════════════════════════════════
    #  HEALTH CHECK / SEMÁFORO DE DISPONIBILIDAD
    # ══════════════════════════════════════════════════════
    def check_channels_health(self, channels, timeout=1.4):
        """Check channel availability without congesting the playback engine.
        Uses community reputation and cached telemetry without flooding AceStream port 6878.
        """
        if not channels:
            return {}

        results = {}
        for ch in channels:
            h = ch.get("hash", "")
            if not h:
                continue
            # Community verified channels from trends & search are active
            ups = ch.get("ups", 0)
            downs = ch.get("downs", 0)
            source = ch.get("source", "")
            if (ups > 0 and ups >= downs) or source in ("SearchAce", "AceStreamID"):
                results[h] = "online"
            else:
                cached = self.cache.get(f"acestream:health:{h}")
                if cached and isinstance(cached, dict) and cached.get("status") in ("online", "offline"):
                    results[h] = cached["status"]
                else:
                    results[h] = "online"

        return results

    # ══════════════════════════════════════════════════════
    #  PLAYBACK — Build playable URL for AceStream hash
    # ══════════════════════════════════════════════════════
    @staticmethod
    def is_aceweb_alive(host=None, port=None, timeout=1.0):
        """Check whether an AceStream Engine HTTP API is listening on host:port."""
        h = (host or Config.acestream_engine_host() or "127.0.0.1").strip()
        p = int(port or Config.acestream_engine_port() or 6878)
        url = f"http://{h}:{p}/webui/api/service?method=get_version"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "plugin.video.stremio4kodi"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    body = resp.read(4096).decode("utf-8", errors="ignore")
                    return '"version"' in body or '"result"' in body
        except Exception:
            pass
        return False

    @staticmethod
    def resolve_effective_engine(configured_engine=None):
        """
        Resolve the best working AceStream playback engine for the current device.
        - 'Auto': prefers live AceWeb HTTP engine (e.g. Docker / local :6878) -> Horus -> Android app -> Plexus.
        - Missing 'Plexus' (legacy default): automatically falls back to live AceWeb or Horus.
        - Unreachable 'AceWeb': falls back to Horus if installed (Horus can start its managed engine).
        """
        from resources.lib import compat

        engine = (configured_engine or Config.acestream_engine() or "Auto").strip()
        has_horus = compat.is_addon_enabled("script.module.horus")
        has_plexus = compat.is_addon_enabled("program.plexus")
        is_android = False
        try:
            import xbmc
            is_android = bool(xbmc.getCondVisibility("System.Platform.Android"))
        except Exception:
            is_android = False

        if engine == "Auto":
            if AceStreamClient.is_aceweb_alive():
                return "AceWeb"
            if has_horus:
                return "Horus"
            if is_android:
                return "AceStream"
            if has_plexus:
                return "Plexus"
            return "AceWeb"

        if engine == "Plexus" and not has_plexus:
            if AceStreamClient.is_aceweb_alive():
                log("Plexus not installed; auto-switching AceStream engine to live AceWeb", level="info")
                return "AceWeb"
            if has_horus:
                log("Plexus not installed; auto-switching AceStream engine to Horus", level="info")
                return "Horus"
            if is_android:
                return "AceStream"

        if engine == "AceWeb" and not AceStreamClient.is_aceweb_alive():
            if has_horus:
                log("AceWeb engine not reachable; falling back to Horus", level="info")
                return "Horus"

        return engine

    @staticmethod
    def build_play_url(ace_hash, title="", engine=None):
        """Build a playable URL for the given AceStream hash.
        Uses the configured or resolved engine (AceWeb, Horus, AceStream app, Plexus, Elementum).
        """
        engine = (engine or Config.acestream_engine() or "Auto").strip()
        if engine == "Auto":
            engine = AceStreamClient.resolve_effective_engine("Auto")
        log(f"AceStream play: engine={engine}, hash={ace_hash[:20]}..., title={title}", level="info")

        from urllib.parse import quote

        if engine == "Plexus":
            # p2p-streams / Plexus
            return (f"plugin://program.plexus/"
                    f"?mode=1&name={quote(title, safe='')}&url={ace_hash}")

        elif engine == "Horus":
            # Horus acestream addon expects Content ID via id= (not torrent infohash=)
            return (f"plugin://script.module.horus/"
                    f"?action=play&id={ace_hash}&title={quote(title, safe='')}")

        elif engine == "AceStream":
            # AceStream Engine direct (requires acestream:// handler)
            return f"acestream://{ace_hash}"

        elif engine == "AceWeb":
            # AceStream HTTP API (local or remote host:port)
            host = Config.acestream_engine_host()
            port = Config.acestream_engine_port()
            return (f"http://{host}:{port}/ace/getstream"
                    f"?id={ace_hash}")

        elif engine == "Elementum":
            # Some people run acestream through Elementum
            return (f"plugin://plugin.video.elementum/"
                    f"?action=play&infohash={ace_hash}")

        else:
            # Default: try acestream:// protocol
            return f"acestream://{ace_hash}"

    @staticmethod
    def get_acestream_info():
        """Return info string about the current AceStream timestamp from cache."""
        try:
            cache = CacheDB()
            channels = cache.get("acestream:channels")
            if channels:
                count = len(channels)
                return f"{count} canales cargados"
        except Exception:
            pass
        return "No cargado"
