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
from resources.lib.mediacore.playback.embedded import EmbeddedEngineProvider
from resources.lib.mediacore.playback.torrserver import TorrServerProvider


class PlaybackManager:
    """Central orchestrator for all playback providers (Kodi UI-agnostic)."""

    def __init__(self, cache: Optional[CacheDB] = None):
        self.embedded = EmbeddedEngineProvider()
        self.torrserver = TorrServerProvider()
        self.debrid = DebridPlaybackProvider()
        self.elementum = ElementumProvider()
        self.acestream = AceStreamPlaybackProvider()
        self.direct = DirectHttpProvider()
        self._cache = cache

        self._providers: List[BasePlaybackProvider] = [
            self.debrid,
            self.embedded,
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

    def _is_elementum_available(self) -> bool:
        """True if Elementum HTTP daemon is alive or plugin.video.elementum is enabled in Kodi."""
        if self.elementum.is_alive(timeout=0.6):
            return True
        from resources.lib import compat
        return compat.is_addon_enabled("plugin.video.elementum")

    def get_preferred_engine(self) -> str:
        """Determines the active torrent engine based on settings and real-time probes."""
        setting = Config.torrent_engine() or "Integrado"
        if setting in ("Integrado", "TorrServer", "Elementum", "Torrest"):
            return setting
        if setting == "Auto":
            if self.embedded.is_alive(timeout=0.6):
                return "Integrado"
            if self.torrserver.is_alive(timeout=0.8):
                return "TorrServer"
            return "Integrado"
        return setting

    @staticmethod
    def _call_provider(provider, release, on_progress=None, cancel_event=None):
        try:
            return provider.resolve(release, on_progress=on_progress, cancel_event=cancel_event)
        except TypeError:
            return provider.resolve(release)

    def resolve(
        self,
        release: StreamRelease,
        confirm_p2p: Optional[Callable[[], bool]] = None,
        notify_fn: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int, str], None]] = None,
        cancel_event=None,
    ) -> PlaybackResult:
        """
        Main entry point for resolving any stream release into a playable Kodi URL.
        Priority:
          1. Live AceStream streams -> AceStreamProvider
          2. Debrid cached streams -> DebridProvider
          3. P2P Torrents -> Motor Integrado / TorrServer / Elementum
          4. Direct HTTP -> DirectHttpProvider
        """
        def _notify(msg: str) -> None:
            if notify_fn is not None:
                try:
                    notify_fn(msg)
                except Exception:
                    pass

        def _cancelled() -> bool:
            return cancel_event is not None and cancel_event.is_set()

        # 1. Live AceStream
        if self.acestream.can_handle(release):
            return self._call_provider(self.acestream, release, on_progress, cancel_event)

        # 2. Debrid (if configured and stream is cached or user has RD enabled)
        if self.debrid.is_configured() and (release.is_debrid_cached or release.is_torrent):
            rd_res = self._call_provider(self.debrid, release, on_progress, cancel_event)
            if rd_res.success or getattr(rd_res, "cancelled_by_user", False):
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
            if _cancelled():
                return PlaybackResult(success=False, title=release.title, cancelled_by_user=True)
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

            if pref == "Integrado":
                emb_res = self._call_provider(self.embedded, release, on_progress, cancel_event)
                if (
                    emb_res.success
                    or getattr(emb_res, "cancelled_by_user", False)
                    or getattr(emb_res, "stalled", False)
                    or _cancelled()
                ):
                    return emb_res
                if self.torrserver.is_alive(timeout=0.8):
                    notice = "Motor Integrado no disponible. Usando TorrServer..."
                    _notify(notice)
                    ts_res = self._call_provider(self.torrserver, release, on_progress, cancel_event)
                    if not ts_res.fallback_notice:
                        ts_res.fallback_notice = notice
                    if ts_res.success or getattr(ts_res, "cancelled_by_user", False) or getattr(ts_res, "stalled", False) or _cancelled():
                        return ts_res
                if self._is_elementum_available():
                    notice = "Motor Integrado no disponible. Usando Elementum..."
                    _notify(notice)
                    el_res = self._call_provider(self.elementum, release, on_progress, cancel_event)
                    if not el_res.fallback_notice:
                        el_res.fallback_notice = notice
                    return el_res
                return emb_res

            elif pref == "TorrServer":
                ts_res = self._call_provider(self.torrserver, release, on_progress, cancel_event)
                if (
                    ts_res.success
                    or getattr(ts_res, "cancelled_by_user", False)
                    or getattr(ts_res, "stalled", False)
                    or _cancelled()
                ):
                    return ts_res
                log("TorrServer not available, cascading on-demand to Motor Integrado...", level="info")
                notice_emb = "TorrServer apagado o no detectado. Usando Motor Integrado..."
                _notify(notice_emb)
                emb_res = self._call_provider(self.embedded, release, on_progress, cancel_event)
                if not emb_res.fallback_notice:
                    emb_res.fallback_notice = notice_emb
                if (
                    emb_res.success
                    or getattr(emb_res, "cancelled_by_user", False)
                    or getattr(emb_res, "stalled", False)
                    or _cancelled()
                ):
                    return emb_res
                if self._is_elementum_available():
                    log("Embedded engine also unavailable, cascading to Elementum...", level="info")
                    notice_el = "TorrServer y Motor Integrado no disponibles. Usando Elementum..."
                    _notify(notice_el)
                    el_res = self._call_provider(self.elementum, release, on_progress, cancel_event)
                    if not el_res.fallback_notice:
                        el_res.fallback_notice = notice_el
                    return el_res
                return emb_res

            elif pref == "Elementum":
                el_res = self._call_provider(self.elementum, release, on_progress, cancel_event)
                if el_res.success or getattr(el_res, "cancelled_by_user", False) or _cancelled():
                    return el_res
                if self.torrserver.is_alive(timeout=0.8):
                    is_stalled = getattr(el_res, "stalled", False)
                    notice = (
                        "Elementum sin descarga (0 B/s). Probando con TorrServer..."
                        if is_stalled
                        else "Elementum no respondió. Usando TorrServer..."
                    )
                    log("Elementum failed/stalled, falling back to active TorrServer...", level="info")
                    _notify(notice)
                    ts_res = self._call_provider(self.torrserver, release, on_progress, cancel_event)
                    if not ts_res.fallback_notice:
                        ts_res.fallback_notice = notice
                    return ts_res
                if not getattr(el_res, "stalled", False):
                    notice_emb = "Elementum no disponible. Usando Motor Integrado..."
                    _notify(notice_emb)
                    emb_res = self._call_provider(self.embedded, release, on_progress, cancel_event)
                    if not emb_res.fallback_notice:
                        emb_res.fallback_notice = notice_emb
                    return emb_res
                return el_res

        # 4. Direct HTTP
        if self.direct.can_handle(release):
            return self._call_provider(self.direct, release, on_progress, cancel_event)

        return PlaybackResult(
            success=False,
            title=release.title,
            error="Ningún proveedor de reproducción disponible para este release",
        )
