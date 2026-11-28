# -*- coding: utf-8 -*-
"""
Embedded Engine Playback Provider (Motor Integrado — rivulet-engine).
Runs completely self-contained without requiring Elementum or external TorrServer.
Zero xbmc* imports inside mediacore/.
"""
import json
import re
import time
from typing import Callable, Optional
import urllib.error
import urllib.parse
import urllib.request

from resources.lib.config import Config
from resources.lib.engine.runtime import DEFAULT_EMBEDDED_URL, get_supervisor, probe_alive
from resources.lib.logger import log
from resources.lib.mediacore.models import PlaybackResult, StreamRelease
from resources.lib.mediacore.playback.base import BasePlaybackProvider

_VIDEO_EXTENSIONS = (
    ".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm", ".flv", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts",
)


def _normalize_trackers(raw_trackers) -> list:
    out = []
    seen = set()
    for entry in raw_trackers or ():
        if not isinstance(entry, str):
            continue
        t = entry.strip()
        if not t or t.lower().startswith("dht:"):
            continue
        if t.lower().startswith("tracker:"):
            t = t[8:].strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def extract_magnet_trackers(magnet_uri: str) -> list:
    if not magnet_uri or not magnet_uri.startswith("magnet:"):
        return []
    try:
        parsed = urllib.parse.urlparse(magnet_uri)
        qs = urllib.parse.parse_qs(parsed.query)
        return _normalize_trackers(qs.get("tr", []))
    except Exception:
        return []


def pick_best_file_idx(stats: dict, season=None, episode=None) -> int:
    """
    Pick target file index from /{infoHash}/create JSON stats.
    Matches SxxExx for series season packs first, else largest video file.
    """
    if not isinstance(stats, dict):
        return -1

    guessed = stats.get("guessedFileIdx")
    files = stats.get("files")

    if isinstance(files, list) and files:
        video_entries = [
            (idx, f)
            for idx, f in enumerate(files)
            if isinstance(f, dict)
            and str(f.get("path") or f.get("name") or "").lower().endswith(_VIDEO_EXTENSIONS)
        ]
        pool = video_entries if video_entries else list(enumerate(files))

        if season and episode and str(season).isdigit() and str(episode).isdigit():
            s_num, e_num = int(season), int(episode)
            ep_pat = re.compile(rf"(?:s0*{s_num}\s*e0*{e_num}\b|\b0*{s_num}x0*{e_num}\b)", re.I)
            ep_matches = [
                (idx, f)
                for idx, f in pool
                if isinstance(f, dict) and ep_pat.search(str(f.get("path") or f.get("name") or ""))
            ]
            if ep_matches:
                best = max(ep_matches, key=lambda pair: float(pair[1].get("length") or 0))
                return best[0]

        if isinstance(guessed, int) and not isinstance(guessed, bool) and guessed >= 0:
            return guessed

        best = max(pool, key=lambda pair: float(pair[1].get("length") or 0) if isinstance(pair[1], dict) else 0.0)
        return best[0]

    if isinstance(guessed, int) and not isinstance(guessed, bool) and guessed >= 0:
        return guessed
    return -1


class EmbeddedEngineProvider(BasePlaybackProvider):
    """Plays P2P torrents via the built-in self-managed rivulet-engine HTTP server."""

    name = "Integrado"
    priority = 1

    def __init__(
        self,
        base_url: Optional[str] = None,
        ensure_running_fn: Optional[Callable[[], bool]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ):
        self._explicit_base_url = base_url.rstrip("/") if base_url else None
        self._ensure_running_fn = ensure_running_fn
        self._sleep = sleep_fn or time.sleep

    @property
    def base_url(self) -> str:
        if self._explicit_base_url:
            return self._explicit_base_url
        return (Config.embedded_engine_url() or DEFAULT_EMBEDDED_URL).rstrip("/")

    def is_alive(self, timeout: Optional[float] = None) -> bool:
        return probe_alive(self.base_url, timeout=timeout or 0.9)

    def can_handle(self, release: StreamRelease) -> bool:
        return release.is_torrent

    def _ensure_started(self, on_progress=None, cancel_event=None) -> bool:
        if self.is_alive(timeout=0.8):
            return True
        if self._ensure_running_fn is not None:
            return bool(self._ensure_running_fn())
        profile_dir, cache_root = Config.embedded_engine_dirs()

        def _dl_prog(done, total):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Cancelado por el usuario")
            if on_progress is not None:
                pct = min(24, max(10, 10 + int((done * 14) / total))) if total else 15
                on_progress(pct, f"Descargando Motor Integrado ({done // 1024} KB)...")

        return get_supervisor().ensure_running(
            profile_dir=profile_dir,
            cache_root=cache_root,
            addon_id=Config.ADDON_ID,
            server_url=self.base_url,
            download_if_missing=True,
            memory_cache_mb=Config.embedded_cache_mb(),
            progress_cb=_dl_prog,
        )

    def _create_torrent(self, info_hash: str, trackers: list, total_budget_s: float = 28.0, cancel_event=None) -> Optional[dict]:
        """Call POST /{infoHash}/create to attach torrent + wait briefly for file metadata."""
        url = f"{self.base_url}/{info_hash}/create"
        sources = [f"dht:{info_hash}"] + [f"tracker:{tr}" for tr in trackers]
        payload = json.dumps({
            "peerSearch": {"min": 40, "max": 200, "sources": sources}
        }).encode("utf-8")

        deadline = time.monotonic() + total_budget_s
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return None
            remaining = max(2.0, min(6.0, deadline - time.monotonic()))
            try:
                req = urllib.request.Request(
                    url,
                    data=payload,
                    headers={"User-Agent": "Kodi", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=remaining) as resp:
                    data = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="ignore"))
                    if isinstance(data, dict) and (data.get("files") or data.get("guessedFileIdx") is not None):
                        return data
            except Exception:
                pass
            if cancel_event is not None and cancel_event.is_set():
                return None
            self._sleep(0.5)
        return None

    def _probe_front_bytes(
        self,
        stream_url: str,
        want_bytes: int = 131072,
        max_wait_s: float = 22.0,
        on_progress=None,
        cancel_event=None,
    ) -> int:
        """
        Verify container header bytes can be read before handing the URL to Kodi VideoPlayer,
        preventing 'CURLE_PARTIAL_FILE / error probing input format' on cold swarms.
        """
        deadline = time.monotonic() + max_wait_s
        got_bytes = 0
        while got_bytes < want_bytes and time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return got_bytes
            remaining = max(2.0, min(6.0, deadline - time.monotonic()))
            try:
                req = urllib.request.Request(
                    stream_url,
                    headers={
                        "User-Agent": "Kodi",
                        "Range": f"bytes={got_bytes}-{want_bytes - 1}",
                    },
                )
                with urllib.request.urlopen(req, timeout=remaining) as resp:
                    chunk = resp.read(65536)
                    if chunk:
                        got_bytes += len(chunk)
                        if on_progress is not None:
                            pct = min(82, 58 + int((got_bytes * 24) / max(1, want_bytes)))
                            on_progress(pct, f"Cargando buffer inicial ({got_bytes // 1024} KB)...")
                        if got_bytes >= 32768:
                            return got_bytes
            except urllib.error.HTTPError as he:
                if he.code in (404, 410):
                    return 0
            except Exception:
                pass
            if cancel_event is not None and cancel_event.is_set():
                return got_bytes
            self._sleep(0.4)
        return got_bytes

    def _remove_torrent(self, info_hash: str) -> None:
        get_supervisor().remove_torrent(info_hash, server_url=self.base_url)

    def resolve(
        self,
        release: StreamRelease,
        on_progress: Optional[Callable[[int, str], None]] = None,
        cancel_event=None,
    ) -> PlaybackResult:
        def _prog(pct: int, msg: str) -> None:
            if on_progress is not None:
                try:
                    on_progress(pct, msg)
                except Exception:
                    pass

        def _cancelled() -> bool:
            return cancel_event is not None and cancel_event.is_set()

        info_hash = (release.info_hash or "").lower()
        uri = release.magnet_uri or release.url
        if not info_hash and uri:
            info_hash = StreamRelease._normalize_hash(uri)
        if not info_hash:
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error="El enlace no contiene infoHash valido para el Motor Integrado",
            )

        _prog(12, "Iniciando Motor Integrado...")
        if not self._ensure_started(on_progress=on_progress, cancel_event=cancel_event):
            if _cancelled():
                return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)
            err_detail = get_supervisor().last_error or "Motor Integrado no disponible en este dispositivo"
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error=err_detail,
            )

        if _cancelled():
            return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)

        trackers = extract_magnet_trackers(uri)
        extra_meta = getattr(release, "extra", {}) or {}
        req_season = extra_meta.get("season")
        req_episode = extra_meta.get("episode")

        _prog(32, "Conectando con semillas y metadatos del torrent...")
        stats = self._create_torrent(info_hash, trackers, cancel_event=cancel_event)
        if _cancelled():
            self._remove_torrent(info_hash)
            return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)
        if stats is None:
            self._remove_torrent(info_hash)
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error="Torrent sin metadatos o sin semillas activas",
                stalled=True,
            )

        file_idx = release.file_idx
        if file_idx is None:
            file_idx = pick_best_file_idx(stats, season=req_season, episode=req_episode)

        tr_q = ("?" + urllib.parse.urlencode([("tr", t) for t in trackers])) if trackers else ""
        stream_url = f"{self.base_url}/{info_hash}/{file_idx}{tr_q}"

        _prog(58, "Verificando inicio del video (cargando buffer)...")
        got = self._probe_front_bytes(stream_url, on_progress=on_progress, cancel_event=cancel_event)
        if _cancelled():
            self._remove_torrent(info_hash)
            return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)
        if got <= 0:
            self._remove_torrent(info_hash)
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error="Torrent sin descarga activa (0 B/s). Elige otro enlace.",
                stalled=True,
            )

        _prog(85, "Video listo. Cargando detalles y subtitulos...")
        log(f"Embedded engine resolved stream ({got} bytes ready): {self.base_url}/{info_hash}/{file_idx}", level="info")
        return PlaybackResult(
            success=True,
            url=stream_url,
            provider=self.name,
            title=release.title,
            message="Reproduciendo con Motor Integrado",
        )
