# -*- coding: utf-8 -*-
"""
Playback Provider Manager (pure domain orchestration, zero xbmc* imports).
Orchestrates playback providers with smart priority, fast health checks, and sub-second fallbacks.
UI prompts/notifications are delegated via optional callbacks or PlaybackResult metadata.
"""
from typing import Callable, List, Optional

from resources.lib.cache import CacheDB
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.mediacore.models import PlaybackResult, StreamRelease
from resources.lib.mediacore.playback.acestream import AceStreamPlaybackProvider
from resources.lib.mediacore.playback.base import BasePlaybackProvider
from resources.lib.mediacore.playback.debrid import DebridPlaybackProvider
from resources.lib.mediacore.playback.direct import DirectHttpProvider
from resources.lib.mediacore.playback.elementum import ElementumProvider
from resources.lib.mediacore.playback.torrserver import TorrServerProvider


class PlaybackManager:
    """Central orchestrator for all playback providers (Kodi UI-agnostic)."""

    def __init__(self, cache: Optional[CacheDB] = None):
        self.torrserver = TorrServerProvider()
        self.debrid = DebridPlaybackProvider()
        self.elementum = ElementumProvider()
        self.acestream = AceStreamPlaybackProvider()
        self.direct = DirectHttpProvider()
        self._cache = cache

        self._providers: List[BasePlaybackProvider] = [
            self.debrid,
            self.torrserver,
            self.elementum,
            self.acestream,
            self.direct,
        ]

    def _get_cache(self) -> CacheDB:
        if self._cache is None:
            self._cache = CacheDB()
        return self._cache

    def _check_p2p_privacy(self, confirm_p2p: Optional[Callable[[], bool]] = None) -> tuple:
        """
        Check Strict Debrid policy and first-time P2P privacy confirmation.
        Returns (allowed: bool, reason: str, blocked_by_policy: bool).
        """
        if Config.strict_debrid():
            log("P2P playback blocked by Strict Debrid mode", level="warning")
            return (
                False,
                "Reproducción P2P local bloqueada por seguridad (Modo Estricto Debrid activo).",
                True,
            )

        cache = self._get_cache()
        if not cache.get("_p2p_privacy_warned"):
            if confirm_p2p is not None:
                try:
                    confirmed = bool(confirm_p2p())
                except Exception:
                    confirmed = True
                if not confirmed:
                    return False, "Cancelado por usuario (Privacidad P2P)", False
            cache.set("_p2p_privacy_warned", True, ttl=31536000)
        return True, "", False

    def get_preferred_engine(self) -> str:
        """Determines the active torrent engine based on settings and real-time probes."""
        setting = Config.torrent_engine() or "TorrServer"
        if setting == "TorrServer":
            return "TorrServer"
        if setting == "Elementum":
            return "Elementum"
        if setting == "Auto":
            if self.torrserver.is_alive(timeout=0.8):
                return "TorrServer"
            if self.elementum.is_alive(timeout=1.0):
                return "Elementum"
            return "TorrServer"
        return setting

    def resolve(
        self,
        release: StreamRelease,
        confirm_p2p: Optional[Callable[[], bool]] = None,
        notify_fn: Optional[Callable[[str], None]] = None,
    ) -> PlaybackResult:
        """
        Main entry point for resolving any stream release into a playable Kodi URL.
        Priority:
          1. Live AceStream streams -> AceStreamProvider
          2. Debrid cached streams -> DebridProvider
          3. P2P Torrents -> TorrServer (with instant <1s Elementum fallback)
          4. Direct HTTP -> DirectHttpProvider
        """
        def _notify(msg: str) -> None:
            if notify_fn is not None:
                try:
                    notify_fn(msg)
                except Exception:
                    pass

        # 1. Live AceStream
        if self.acestream.can_handle(release):
            return self.acestream.resolve(release)

        # 2. Debrid (if configured and stream is cached or user has RD enabled)
        if self.debrid.is_configured() and (release.is_debrid_cached or release.is_torrent):
            rd_res = self.debrid.resolve(release)
            if rd_res.success:
                return rd_res
            log("Debrid resolution failed or stream not cached, falling back to torrent engine...", level="info")
            if Config.strict_debrid():
                return PlaybackResult(
                    success=False,
                    provider="Debrid",
                    title=release.title,
                    error="Modo Estricto Debrid: el archivo no está en caché y P2P está desactivado",
                    blocked_by_policy=True,
                )

        # 3. P2P Torrents
        if release.is_torrent:
            allowed, reason, blocked = self._check_p2p_privacy(confirm_p2p=confirm_p2p)
            if not allowed:
                return PlaybackResult(
                    success=False,
                    title=release.title,
                    error=reason,
                    blocked_by_policy=blocked,
                )

            pref = self.get_preferred_engine()
            log(f"Resolving P2P torrent via preferred engine: {pref}", level="info")

            if pref == "TorrServer":
                ts_res = self.torrserver.resolve(release)
                if ts_res.success:
                    return ts_res
                log("TorrServer not available, initiating sub-second Elementum fallback...", level="info")
                notice = "TorrServer no detectado. Usando Elementum..."
                _notify(notice)
                el_res = self.elementum.resolve(release)
                if not el_res.fallback_notice:
                    el_res.fallback_notice = notice
                return el_res

            elif pref == "Elementum":
                el_res = self.elementum.resolve(release)
                if el_res.success:
                    return el_res
                if self.torrserver.is_alive(timeout=0.8):
                    log("Elementum failed, falling back to active TorrServer...", level="info")
                    notice = "Elementum no respondió. Usando TorrServer..."
                    _notify(notice)
                    ts_res = self.torrserver.resolve(release)
                    if not ts_res.fallback_notice:
                        ts_res.fallback_notice = notice
                    return ts_res
                return el_res

        # 4. Direct HTTP
        if self.direct.can_handle(release):
            return self.direct.resolve(release)

        return PlaybackResult(
            success=False,
            title=release.title,
            error="Ningún proveedor de reproducción disponible para este release",
        )
