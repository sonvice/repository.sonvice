# -*- coding: utf-8 -*-
"""
Embedded Engine Playback Provider (Motor Integrado — rivulet-engine).
Runs completely self-contained without requiring Elementum or external TorrServer.
Zero xbmc* imports inside mediacore/.
"""
import json
import re
import struct
import threading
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
        self._attempt_lock = threading.Lock()
        self._active_attempts = {}
        self._attempt_seq = 0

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
        if self._ensure_running_fn is not None:
            if self.is_alive(timeout=0.8):
                return True
            return bool(self._ensure_running_fn())
        profile_dir, cache_root = Config.embedded_engine_dirs()

        def _dl_prog(done, total):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Cancelado por el usuario")
            if on_progress is not None:
                pct = min(24, max(10, 10 + int((done * 14) / total))) if total else 15
                on_progress(pct, f"Descargando Motor Integrado ({done // 1024} KB)...")

        # Always pass through supervisor.ensure_running so an already-running engine also receives speed tuning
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
        """Call POST /{infoHash}/create to attach torrent + wait for file metadata."""
        url = f"{self.base_url}/{info_hash}/create"
        sources = [f"dht:{info_hash}"] + [f"tracker:{tr}" for tr in trackers]
        payload = json.dumps({
            "peerSearch": {"min": 40, "max": 200, "sources": sources}
        }).encode("utf-8")

        deadline = time.monotonic() + total_budget_s
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return None
            # Allow up to 18s per request so Go's r.Context() is not cancelled mid-ut_metadata handshake
            remaining = max(2.0, min(18.0, deadline - time.monotonic()))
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
        want_bytes: int = 262144,
        max_wait_s: float = 34.0,
        on_progress=None,
        cancel_event=None,
    ) -> int:
        """
        Verify container header & initial video cushion before handing the URL to Kodi VideoPlayer,
        preventing 'CURLE_PARTIAL_FILE / error probing input format' on cold swarms.
        """
        start_ts = time.monotonic()
        deadline = start_ts + max_wait_s
        got_bytes = 0
        self._last_header_sample = b""
        while got_bytes < want_bytes and time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return got_bytes
            # Hold a continuous HTTP connection (up to 32s on initial byte) for cold P2P piece #1
            # instead of aborting Go's r.Context() mid-download.
            cap = 32.0 if got_bytes == 0 else 14.0
            remaining = max(4.0, min(cap, max(4.0, deadline - time.monotonic())))
            try:
                req = urllib.request.Request(
                    stream_url,
                    headers={
                        "User-Agent": "Kodi",
                        "Range": f"bytes={got_bytes}-{want_bytes - 1}",
                    },
                )
                with urllib.request.urlopen(req, timeout=remaining) as resp:
                    cr = str(resp.headers.get("Content-Range") or "")
                    while got_bytes < want_bytes:
                        if cancel_event is not None and cancel_event.is_set():
                            return got_bytes
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        if len(self._last_header_sample) < 65536:
                            self._last_header_sample += chunk[: 65536 - len(self._last_header_sample)]
                        got_bytes += len(chunk)
                        if on_progress is not None:
                            pct = min(74, 58 + int((got_bytes * 16) / max(1, want_bytes)))
                            on_progress(pct, f"Cargando buffer inicial ({got_bytes // 1024} KB)...")
                        elapsed = time.monotonic() - start_ts
                        if (
                            got_bytes >= 196608
                            or (got_bytes >= 65536 and elapsed >= 2.0)
                            or (got_bytes >= 36864 and elapsed >= 3.5)
                        ):
                            return got_bytes
                        if "/" in cr:
                            tot_s = cr.rsplit("/", 1)[-1].strip()
                            if tot_s.isdigit() and got_bytes >= int(tot_s):
                                return got_bytes
                        if got_bytes >= want_bytes or time.monotonic() >= deadline:
                            break
                    if got_bytes >= 36864:
                        return got_bytes
            except urllib.error.HTTPError as he:
                if he.code in (404, 410):
                    return 0
            except Exception:
                pass
            if cancel_event is not None and cancel_event.is_set():
                return got_bytes
            self._sleep(0.35)
        return got_bytes

    @staticmethod
    def _extract_file_length(stats: dict, file_idx: int) -> int:
        if not isinstance(stats, dict):
            return 0
        files = stats.get("files")
        if not isinstance(files, list) or file_idx < 0 or file_idx >= len(files):
            return 0
        entry = files[file_idx]
        if not isinstance(entry, dict):
            return 0
        try:
            return max(0, int(entry.get("length") or 0))
        except (TypeError, ValueError):
            return 0

    def _read_range_bytes(self, stream_url: str, start: int, end: int, timeout_s: float = 8.0) -> bytes:
        if end < start or start < 0:
            return b""
        req = urllib.request.Request(
            stream_url,
            headers={
                "User-Agent": "Kodi",
                "Range": f"bytes={start}-{end}",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read(max(1, end - start + 1))

    def _warm_range_span(
        self,
        stream_url: str,
        start: int,
        length: int,
        file_length: int,
        deadline: float,
        label: str,
        base_pct: int = 75,
        span_pct: int = 9,
        on_progress=None,
        cancel_event=None,
    ) -> int:
        if file_length <= 0 or length <= 0:
            return 0
        end_limit = min(file_length, start + length)
        cur = max(0, start)
        total = max(1, end_limit - cur)
        warmed = 0
        chunk_size = 524288  # 512 KB slices fit cleanly inside Kodi/HTTP timeouts
        while cur < end_limit and time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return warmed
            req_end = min(end_limit - 1, cur + chunk_size - 1)
            remaining = max(3.0, min(12.0, deadline - time.monotonic()))
            try:
                data = self._read_range_bytes(stream_url, cur, req_end, timeout_s=remaining)
            except Exception:
                data = b""
            if not data:
                break
            warmed += len(data)
            cur += len(data)
            if on_progress is not None:
                pct = min(base_pct + span_pct, base_pct + int((warmed * span_pct) / total))
                mb_done = warmed / (1024 * 1024)
                mb_tot = total / (1024 * 1024)
                if mb_tot >= 0.9:
                    on_progress(pct, f"{label} ({mb_done:.1f}/{mb_tot:.1f} MB)...")
                else:
                    on_progress(pct, f"{label} ({warmed // 1024} KB)...")
        return warmed

    def _warm_container_indices(
        self,
        stream_url: str,
        file_length: int,
        header_bytes: bytes = b"",
        max_wait_s: float = 28.0,
        on_progress=None,
        cancel_event=None,
    ) -> None:
        """
        Pre-warm non-faststart MP4 `moov` atoms (after `free`/`mdat`) or MKV/AVI tail indices
        so Kodi's FFmpeg demuxer does not hit CFileCurl's ~10s read timeout on EOF seeks.
        """
        if file_length <= 524288:
            return
        deadline = time.monotonic() + max_wait_s

        if len(header_bytes) >= 8 and header_bytes[4:8] == b"ftyp":
            off = 0
            found_moov = False
            for _ in range(16):
                if off >= file_length or time.monotonic() >= deadline:
                    break
                if cancel_event is not None and cancel_event.is_set():
                    return
                if off + 16 <= len(header_bytes):
                    box_hdr = header_bytes[off: off + 16]
                else:
                    remaining = max(2.0, min(8.0, deadline - time.monotonic()))
                    try:
                        box_hdr = self._read_range_bytes(
                            stream_url, off, min(file_length - 1, off + 15), timeout_s=remaining
                        )
                    except Exception:
                        break
                if len(box_hdr) < 8:
                    break
                sz32, box_type = struct.unpack(">I4s", box_hdr[:8])
                if sz32 == 1:
                    if len(box_hdr) < 16:
                        break
                    sz = struct.unpack(">Q", box_hdr[8:16])[0]
                elif sz32 == 0:
                    sz = file_length - off
                else:
                    sz = sz32
                if sz < 8 or off + sz > file_length + 8:
                    break
                if box_type == b"moov":
                    found_moov = True
                    # Faststart MP4 has moov near offset 0; warm up to 16 MB when located later (e.g. EOF)
                    if off >= 65536 or sz > 65536:
                        if on_progress is not None:
                            on_progress(75, "Cargando indice MP4 para inicio rapido...")
                        self._warm_range_span(
                            stream_url,
                            off,
                            min(sz, 16 * 1024 * 1024),
                            file_length,
                            deadline,
                            "Cargando indice MP4",
                            base_pct=75,
                            span_pct=9,
                            on_progress=on_progress,
                            cancel_event=cancel_event,
                        )
                    break
                off += sz

            if not found_moov and time.monotonic() < deadline:
                tail_start = max(0, file_length - 1048576)
                self._warm_range_span(
                    stream_url,
                    tail_start,
                    file_length - tail_start,
                    file_length,
                    deadline,
                    "Preparando cierre MP4",
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
            return

        # Non-MP4 containers (MKV/WebM/AVI): warm EOF seek table (Cues / idx1)
        if on_progress is not None:
            on_progress(76, "Cargando indices de reproduccion...")
        tail_start = max(0, file_length - 524288)
        self._warm_range_span(
            stream_url,
            tail_start,
            file_length - tail_start,
            file_length,
            deadline,
            "Cargando indices de reproduccion",
            on_progress=on_progress,
            cancel_event=cancel_event,
        )

    def _warm_resume_offset(
        self,
        stream_url: str,
        file_length: int,
        resume_ratio,
        max_wait_s: float = 10.0,
        on_progress=None,
        cancel_event=None,
    ) -> None:
        """Pre-warm pieces around target resume offset so immediate seekTime() does not stall cold."""
        try:
            ratio = float(resume_ratio or 0.0)
        except (TypeError, ValueError):
            return
        if ratio <= 0.01 or ratio >= 0.96 or file_length <= 2 * 1024 * 1024:
            return
        target_off = max(0, min(file_length - 524288, int(file_length * ratio)))
        if on_progress is not None:
            on_progress(82, "Preparando posicion de reanudacion...")
        deadline = time.monotonic() + max_wait_s
        self._warm_range_span(
            stream_url,
            target_off,
            524288,
            file_length,
            deadline,
            "Preparando punto de reanudacion",
            base_pct=82,
            span_pct=3,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )

    def _begin_attempt(self, info_hash: str) -> int:
        with self._attempt_lock:
            self._attempt_seq += 1
            seq = self._attempt_seq
            self._active_attempts[info_hash] = seq
            return seq

    def _remove_torrent_if_current(self, info_hash: str, attempt_id: int) -> None:
        with self._attempt_lock:
            if self._active_attempts.get(info_hash) != attempt_id:
                return
        self._remove_torrent(info_hash)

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

        attempt_id = self._begin_attempt(info_hash)
        extra_meta = getattr(release, "extra", {}) or {}
        extra_trs = release.extra_trackers() if hasattr(release, "extra_trackers") else []
        trackers = _normalize_trackers(list(extra_trs) + extract_magnet_trackers(uri))
        req_season = extra_meta.get("season")
        req_episode = extra_meta.get("episode")

        _prog(32, "Conectando con semillas y metadatos del torrent...")
        stats = self._create_torrent(info_hash, trackers, cancel_event=cancel_event)
        if _cancelled():
            self._remove_torrent_if_current(info_hash, attempt_id)
            return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)
        if stats is None:
            log(f"Embedded engine metadata timeout ({info_hash}) after /create budget", level="warning")
            self._remove_torrent_if_current(info_hash, attempt_id)
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error="Torrent sin metadatos o sin semillas activas",
                stalled=True,
            )

        files_list = stats.get("files") if isinstance(stats, dict) else None
        file_idx = release.file_idx
        if (
            file_idx is None
            or not isinstance(file_idx, int)
            or isinstance(file_idx, bool)
            or (isinstance(files_list, list) and files_list and not (0 <= file_idx < len(files_list)))
        ):
            file_idx = pick_best_file_idx(stats, season=req_season, episode=req_episode)

        tr_q = ("?" + urllib.parse.urlencode([("tr", t) for t in trackers])) if trackers else ""
        stream_url = f"{self.base_url}/{info_hash}/{file_idx}{tr_q}"

        _prog(58, "Verificando inicio del video (cargando buffer)...")
        got = self._probe_front_bytes(stream_url, on_progress=on_progress, cancel_event=cancel_event)
        if _cancelled():
            self._remove_torrent_if_current(info_hash, attempt_id)
            return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)
        if got <= 0:
            log(
                f"Embedded engine stalled reading initial bytes ({info_hash}/{file_idx}, "
                f"peers={stats.get('peers') if isinstance(stats, dict) else '?'})",
                level="warning",
            )
            self._remove_torrent_if_current(info_hash, attempt_id)
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error="Torrent sin descarga activa (0 B/s). Elige otro enlace.",
                stalled=True,
            )

        file_length = self._extract_file_length(stats, file_idx)
        self._warm_container_indices(
            stream_url,
            file_length=file_length,
            header_bytes=getattr(self, "_last_header_sample", b""),
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
        if _cancelled():
            self._remove_torrent_if_current(info_hash, attempt_id)
            return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)

        self._warm_resume_offset(
            stream_url,
            file_length=file_length,
            resume_ratio=extra_meta.get("resume_ratio"),
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
        if _cancelled():
            self._remove_torrent_if_current(info_hash, attempt_id)
            return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)

        _prog(85, "Video listo. Cargando detalles y subtitulos...")
        log(f"Embedded engine resolved stream ({got} bytes ready): {self.base_url}/{info_hash}/{file_idx}", level="info")
        return PlaybackResult(
            success=True,
            url=stream_url,
            provider=self.name,
            title=release.title,
            message="Reproduciendo con Motor Integrado",
        )
