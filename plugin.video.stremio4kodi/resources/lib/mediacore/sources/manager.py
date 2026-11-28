# -*- coding: utf-8 -*-
"""
Sources Manager - Orchestrates multi-source scraping in parallel.
Queries Stremio addons, Torznab (Jackett/Prowlarr), and DHT simultaneously
using bounded daemon fan-out (never blocks Kodi shutdown).
"""
import threading
from typing import Callable, List, Optional

from resources.lib.fanout import map_bounded
from resources.lib.logger import log
from resources.lib.mediacore.models import MediaItem, StreamRelease
from resources.lib.mediacore.sources.base import BaseSource
from resources.lib.mediacore.sources.dht import DhtSource
from resources.lib.mediacore.sources.live import LiveAceStreamSource
from resources.lib.mediacore.sources.stremio import StremioSource
from resources.lib.mediacore.sources.torznab import TorznabSource


class SourcesManager:
    """Dispatches search queries across all enabled sources concurrently."""

    def __init__(self):
        self.stremio = StremioSource()
        self.torznab = TorznabSource()
        self.dht = DhtSource()
        self.live = LiveAceStreamSource()

        self._sources: List[BaseSource] = [
            self.stremio,
            self.torznab,
            self.dht,
            self.live,
        ]

    def search_all(
        self,
        item: MediaItem,
        on_progress: Optional[Callable[[int, str], None]] = None,
    ) -> List[StreamRelease]:
        """
        Executes parallel search across all applicable enabled sources.
        Aggregates results into a single list of StreamRelease objects.
        """
        is_vod = getattr(item, "media_type", "") in ("movie", "series", "episode", "tv", "tvshow")
        enabled = [
            s for s in self._sources
            if s.is_enabled() and not (is_vod and s is self.live)
        ]
        if not enabled:
            return []

        total = len(enabled)
        progress_lock = threading.Lock()
        done_count = [0]

        def _report(src_name: str):
            if on_progress is None:
                return
            with progress_lock:
                done_count[0] += 1
                pct = 15 + int(70 * (done_count[0] / float(total)))
                try:
                    on_progress(pct, f"Fuentes: {src_name} ({done_count[0]}/{total})")
                except Exception:
                    pass

        def _run_source(src: BaseSource) -> List[StreamRelease]:
            try:
                res = src.search(item)
                if res:
                    log(f"Source '{src.name}' returned {len(res)} streams", level="info")
                return res or []
            except Exception as e:
                log(f"Source {src.name} search error: {e}", level="warning")
                return []
            finally:
                _report(src.name)

        batches = map_bounded(_run_source, enabled, max_workers=min(len(enabled), 6))
        all_releases: List[StreamRelease] = []
        for batch in batches:
            all_releases.extend(batch)
        return all_releases
