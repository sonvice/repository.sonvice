# -*- coding: utf-8 -*-
"""
DHT & Public Index Search Engine.
Queries Bitsearch, Apibay (The Pirate Bay) and SolidTorrents in parallel.
Supports category filtering: movies, series, and music.
"""
import json
import time
import urllib.parse

from resources.lib.fanout import collect_bounded
from resources.lib.logger import log
from resources.lib.textutil import safe_url_for_log

class BitsearchClient:
    def __init__(self):
        pass

    def trending(self, trend_type="48h"):
        """
        Get trending torrents from Apibay precompiled JSON.
        Types: "48h" (Top 48 hours), "recent" (Top recent)
        """
        if trend_type == "recent":
            url = "https://apibay.org/precompiled/data_top100_recent.json"
        else:
            url = "https://apibay.org/precompiled/data_top100_48h.json"
            
        log(f"Fetching trending torrents: {url}", level="info")
        data = self._get_json(url)
        if not data or not isinstance(data, list):
            log("Trending request failed or data is not a list", level="warning")
            return []
            
        streams = []
        for item in data:
            infohash = item.get("info_hash") or item.get("infoHash")
            if not infohash or infohash == "0000000000000000000000000000000000000000":
                continue
            try:
                size = int(item.get("size") or 0)
            except Exception:
                size = 0
            try:
                seeds = int(item.get("seeders") or 0)
            except Exception:
                seeds = 0
                
            streams.append(self._format_stream(
                title=item.get("name", "Unknown"),
                infohash=infohash,
                size=size,
                seeds=seeds,
                source="Apibay Trending",
                category="Top"
            ))
            
        return streams

    def search(self, query, category="movies"):
        """
        Search torrents across Bitsearch, Apibay and SolidTorrents in parallel.
        Returns a merged, deduped list of streams.
        """
        log(f"Multi-search query: '{query}' | category: '{category}'", level="info")
        
        funcs = [
            (self._search_bitsearch, "Bitsearch"),
            (self._search_apibay, "Apibay"),
            (self._search_solidtorrents, "SolidTorrents")
        ]
        
        all_streams = []
        def _run_source(pair):
            func, name = pair
            results = func(query, category)
            log(f"Search source '{name}' returned {len(results)} results", level="info")
            return results

        batches = collect_bounded(
            _run_source,
            funcs,
            max_workers=3,
            on_error=lambda pair, exc: log(f"Search source '{pair[1]}' failed: {exc}", level="error"),
        )
        for batch in batches:
            all_streams.extend(batch)

        # Deduplicate by infohash (case-insensitive)
        seen = set()
        unique_streams = []
        for s in all_streams:
            h = s.get("infoHash", "").lower()
            if not h or h in seen:
                continue
            seen.add(h)
            unique_streams.append(s)
            
        log(f"Multi-search completed: {len(unique_streams)} unique results", level="info")
        return unique_streams

    def _search_bitsearch(self, query, category):
        # Category mapping: Movies=2, TV=3, Music=7
        cat_map = {"movies": 2, "series": 3, "music": 7}
        cat_id = cat_map.get(category, 2)
        
        encoded_q = urllib.parse.quote(query)
        url = f"https://bitsearch.eu/api/v1/search?q={encoded_q}&category={cat_id}&sort=seeders&limit=50"
        data = self._get_json(url)
        if not data or not data.get("success"):
            return []
            
        results = data.get("results", [])
        streams = []
        for item in results:
            infohash = item.get("infohash") or item.get("infoHash")
            if not infohash:
                continue
            size = int(item.get("size") or 0)
            seeds = int(item.get("seeders") or 0)
            streams.append(self._format_stream(
                title=item.get("title", "Unknown"),
                infohash=infohash,
                size=size,
                seeds=seeds,
                source="Bitsearch",
                category=item.get("category", "Video")
            ))
        return streams

    def _search_apibay(self, query, category):
        # Category mapping: Movies=201 (Movies), Series=205 (TV), Music=101 (Music)
        cat_map = {"movies": 201, "series": 205, "music": 101}
        cat_id = cat_map.get(category, 201)
        
        # The Pirate Bay API
        encoded_q = urllib.parse.quote(query)
        url = f"https://apibay.org/q.php?q={encoded_q}&cat={cat_id}"
        data = self._get_json(url)
        if not data or not isinstance(data, list):
            return []
            
        if len(data) == 1 and data[0].get("id") == "0":
            return []

        streams = []
        for item in data:
            infohash = item.get("info_hash") or item.get("infoHash")
            if not infohash or infohash == "0000000000000000000000000000000000000000":
                continue
            try:
                size = int(item.get("size") or 0)
            except Exception:
                size = 0
            try:
                seeds = int(item.get("seeders") or 0)
            except Exception:
                seeds = 0
                
            streams.append(self._format_stream(
                title=item.get("name", "Unknown"),
                infohash=infohash,
                size=size,
                seeds=seeds,
                source="Apibay",
                category="Torrent"
            ))
        return streams

    def _search_solidtorrents(self, query, category):
        # Category mapping: Movies=video, Series=video, Music=audio
        cat_map = {"movies": "video", "series": "video", "music": "audio"}
        cat_name = cat_map.get(category, "video")
        
        encoded_q = urllib.parse.quote(query)
        url = f"https://solidtorrents.net/api/v1/search?q={encoded_q}&category={cat_name}&sort=seeders&limit=50"
        data = self._get_json(url)
        if not data or "results" not in data:
            return []
            
        results = data.get("results", [])
        streams = []
        for item in results:
            infohash = item.get("infohash") or item.get("infoHash")
            if not infohash:
                continue
            size = int(item.get("size") or 0)
            seeds = int(item.get("seeders") or 0)
            streams.append(self._format_stream(
                title=item.get("title", "Unknown"),
                infohash=infohash,
                size=size,
                seeds=seeds,
                source="SolidTorrents",
                category="Torrent"
            ))
        return streams

    def _format_stream(self, title, infohash, size, seeds, source, category):
        size_gb = size / (1024 * 1024 * 1024)
        size_str = f"{size_gb:.2f} GB" if size_gb >= 1 else f"{size / (1024 * 1024):.2f} MB"
        return {
            "name": f"DHT | {category}",
            "title": f"{title}\nS:{seeds} | {size_str} ({source})",
            "infoHash": infohash,
            "seeds": seeds,
            "size": size,
            "_addon": source
        }

    def _get_json(self, url, timeout=4.5):
        start = time.monotonic()
        total_t = max(2.0, float(timeout))
        deadline = start + total_t
        try:
            import requests
            resp = requests.get(
                url,
                headers={"User-Agent": "plugin.video.stremio4kodi"},
                timeout=(min(2.0, total_t), min(3.5, total_t)),
            )
            if resp.status_code in (400, 401, 403, 404, 410, 422, 429):
                return None
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            log(f"HTTP GET requests error [{safe_url_for_log(url)}]: {type(e).__name__}", level="debug")

        rem = deadline - time.monotonic()
        if rem < 1.5:
            return None

        try:
            import subprocess
            max_t = max(2, int(round(rem)))
            result = subprocess.run(
                [
                    "curl", "-4", "-sL", "--connect-timeout", "2",
                    "--max-time", str(max_t),
                    "-H", "User-Agent: plugin.video.stremio4kodi",
                    url,
                ],
                capture_output=True, text=True, timeout=max_t + 1,
            )
            if result.stdout:
                return json.loads(result.stdout)
        except Exception as e:
            log(f"HTTP GET curl error [{safe_url_for_log(url)}]: {type(e).__name__}", level="debug")

        return None
