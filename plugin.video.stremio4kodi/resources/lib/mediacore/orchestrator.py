# -*- coding: utf-8 -*-
"""
MediaCore Orchestrator - Central Brain of Stremio for Kodi.
Implements the 'One UI, One Media Core' architecture.
Coordinates Metadata Hub, Sources Hub, Scoring Engine, and Playback Hub.
"""
from typing import Any, Callable, Dict, List, Optional

from resources.lib.cache import CacheDB
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.mediacore.metadata.manager import MetadataManager
from resources.lib.mediacore.models import MediaItem, PlaybackResult, StreamRelease
from resources.lib.mediacore.playback.manager import PlaybackManager
from resources.lib.mediacore.scoring.ranker import ScoringEngine
from resources.lib.mediacore.sources.manager import SourcesManager


class MediaCore:
    """The central orchestrator connecting all layers."""

    _instance = None

    def __new__(cls, *args, **kwargs):
        if kwargs or args:
            # Explicit dependency injection creates an isolated instance (unit testing)
            inst = super(MediaCore, cls).__new__(cls)
            inst._initialized = False
            return inst
        if not cls._instance:
            cls._instance = super(MediaCore, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(
        self,
        metadata: Optional[MetadataManager] = None,
        sources: Optional[SourcesManager] = None,
        scoring: Optional[ScoringEngine] = None,
        playback: Optional[PlaybackManager] = None,
        cache: Optional[CacheDB] = None,
    ):
        if getattr(self, "_initialized", False):
            return
        self.cache = cache if cache is not None else CacheDB()
        self.metadata = metadata if metadata is not None else MetadataManager()
        self.sources = sources if sources is not None else SourcesManager()
        self.scoring = scoring if scoring is not None else ScoringEngine()
        self.playback = playback if playback is not None else PlaybackManager(cache=self.cache)
        self._initialized = True
        log("MediaCore Orchestrator initialized (One UI, One Media Core)", level="info")

    def get_metadata(self, media_type: str, item_id: str) -> Optional[MediaItem]:
        """Fetches metadata for a movie or TV show."""
        return self.metadata.get_item(media_type, item_id)

    def get_streams(
        self,
        item: MediaItem,
        on_progress: Optional[Callable[[int, str], None]] = None,
    ) -> List[StreamRelease]:
        """
        Orchestrates stream discovery and ranking for a media item:
        1. Checks local cache.
        2. Queries all applicable enabled sources in parallel.
        3. Normalizes, deduplicates, and ranks streams according to user preferences.
        4. Caches and returns final list.
        """
        cache_key = f"mediacore:streams:v3:{item.media_type}:{item.imdb_id or item.tmdb_id}:{item.season}:{item.episode}"
        if Config.cache_enabled():
            cached = self.cache.get(cache_key)
            if cached and isinstance(cached, list):
                log(f"MediaCore returning {len(cached)} cached streams for '{item.title}'", level="info")
                return [StreamRelease(**s) for s in cached]

        if on_progress is not None:
            try:
                on_progress(12, "Consultando proveedores de fuentes...")
            except Exception:
                pass

        log(f"MediaCore fetching streams for: {item}", level="info")
        raw_releases = self.sources.search_all(item, on_progress=on_progress)
        if not raw_releases:
            log(f"MediaCore found 0 releases across all sources for '{item.title}'", level="warning")
            return []

        if on_progress is not None:
            try:
                on_progress(90, "Ordenando por idioma, calidad y semillas...")
            except Exception:
                pass

        ranked = self.scoring.process_and_rank(raw_releases)

        if Config.cache_enabled() and ranked:
            stream_ttl = max(3600, Config.cache_ttl_seconds())
            self.cache.set(cache_key, [r.to_dict() for r in ranked], ttl=stream_ttl)

        log(f"MediaCore returning {len(ranked)} ranked streams for '{item.title}'", level="info")
        return ranked

    def resolve_playback(
        self,
        release: StreamRelease,
        confirm_p2p: Optional[Callable[[], bool]] = None,
        notify_fn: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int, str], None]] = None,
        cancel_event=None,
    ) -> PlaybackResult:
        """
        Resolves stream release into a playable Kodi URL using the prioritized
        playback pipeline (Motor Integrado -> TorrServer -> Real-Debrid -> Elementum).
        """
        log(f"MediaCore resolving playback for: {release.title} ({release.source_name})", level="info")
        return self.playback.resolve(
            release,
            confirm_p2p=confirm_p2p,
            notify_fn=notify_fn,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )

    def check_engines_health(self) -> Dict[str, Any]:
        """Returns the real-time status of all engines for the UI status manager."""
        return {
            "integrado": {
                "alive": self.playback.embedded.is_alive(timeout=0.8),
                "url": self.playback.embedded.base_url,
            },
            "torrserver": {
                "alive": self.playback.torrserver.is_alive(timeout=0.8),
                "host": self.playback.torrserver.host,
                "port": self.playback.torrserver.port,
            },
            "elementum": {
                "alive": self.playback.elementum.is_alive(timeout=1.0),
            },
            "debrid": {
                "configured": self.playback.debrid.is_configured(),
                "provider": self.playback.debrid._client.get_active_provider_name() if self.playback.debrid.is_configured() else "Ninguno",
            },
            "acestream": {
                "alive": self.playback.acestream.is_alive(timeout=1.0),
                "engine": Config.acestream_engine(),
            },
            "torznab": {
                "enabled": self.sources.torznab.is_enabled(),
                "url": Config.torznab_url() if self.sources.torznab.is_enabled() else "",
            },
        }
