"""
Elementum Playback Provider
Local BitTorrent streaming via Elementum daemon on http://127.0.0.1:65220.
Used as fallback or primary if user explicitly selects Elementum.
"""

import json
import threading
import urllib.error
import urllib.request
import urllib.parse
from typing import Optional

from resources.lib.mediacore.models import StreamRelease, PlaybackResult
from resources.lib.mediacore.playback.base import BasePlaybackProvider
from resources.lib.config import Config
from resources.lib.logger import log

ELEMENTUM_API_BASE = "http://127.0.0.1:65220"


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevents following redirects so Kodi can receive the direct stream URL."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ElementumProvider(BasePlaybackProvider):
    name = "Elementum"
    priority = 3  # Fallback engine

    def is_alive(self, timeout: Optional[float] = None) -> bool:
        t = timeout or 1.0
        try:
            req = urllib.request.Request("http://127.0.0.1:65220/", headers={"User-Agent": "Kodi"})
            with urllib.request.urlopen(req, timeout=t) as r:
                return True
        except Exception:
            return False

    def can_handle(self, release: StreamRelease) -> bool:
        return release.is_torrent

    def _try_recover(self) -> bool:
        """Attempts auto-healing Elementum if daemon is offline."""
        if not Config.elementum_auto_heal():
            return False
        try:
            from resources.lib import dependencies
            return dependencies.heal_elementum_if_needed()
        except Exception as e:
            log(f"Elementum auto-heal notice: {e}", level="warning")
            return False

    def _api_get_json(self, path: str, timeout: float = 1.5):
        """Query Elementum JSON endpoint safely; returns parsed JSON or None."""
        try:
            req = urllib.request.Request(
                f"{ELEMENTUM_API_BASE}{path}",
                headers={"User-Agent": "Kodi"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", errors="ignore"))
        except Exception:
            return None

    def _api_trigger(self, path: str, timeout: float = 1.5) -> bool:
        """Fire a lightweight GET control call to Elementum daemon."""
        try:
            req = urllib.request.Request(
                f"{ELEMENTUM_API_BASE}{path}",
                headers={"User-Agent": "Kodi"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                r.read(64)
            return True
        except Exception:
            return False

    @staticmethod
    def _extract_target_hash(release: StreamRelease, uri: str) -> str:
        raw = release.info_hash or ""
        if not raw and uri:
            raw = uri
        return StreamRelease._normalize_hash(raw) if ("btih:" in raw.lower() or len(raw.strip()) in (32, 40)) else ""

    def _prepare_torrents(self, target_hash: str) -> None:
        """
        Clean or pause competing/leftover torrents before starting playback,
        and resume the target torrent if already loaded in a paused state.
        """
        torrents = self._api_get_json("/torrents/list", timeout=1.5)
        if not isinstance(torrents, list):
            return
        keep_dl = Config.download_playback_enabled()
        target_norm = (target_hash or "").lower()
        for t in torrents:
            tid = str(t.get("id") or "").lower()
            thash = str(t.get("info_hash") or tid).lower()
            if not tid and not thash:
                continue
            tid_or_hash = tid or thash
            status = str(t.get("status") or "")
            if target_norm and (tid == target_norm or thash == target_norm):
                if status == "Paused" and self._api_trigger(f"/torrents/resume/{tid_or_hash}"):
                    log(f"Resumed paused Elementum target torrent before play: {tid_or_hash}", level="info")
            else:
                if not keep_dl:
                    if self._api_trigger(f"/torrents/delete/{tid_or_hash}?files=false", timeout=2.0):
                        log(f"Cleaned competing Elementum torrent before play: {tid_or_hash}", level="info")
                elif status != "Paused":
                    if self._api_trigger(f"/torrents/pause/{tid_or_hash}"):
                        log(f"Paused competing Elementum torrent before play: {tid_or_hash}", level="info")

    def _cleanup_aborted_torrent(self, target_hash: str) -> None:
        """Remove or pause a cancelled/aborted torrent so it does not stay at 0% in overlay."""
        if not target_hash:
            return
        torrents = self._api_get_json("/torrents/list", timeout=1.5)
        if not isinstance(torrents, list):
            return
        keep_dl = Config.download_playback_enabled()
        target_norm = target_hash.lower()
        for t in torrents:
            tid = str(t.get("id") or "").lower()
            thash = str(t.get("info_hash") or tid).lower()
            if tid == target_norm or thash == target_norm:
                tid_or_hash = tid or thash
                if not keep_dl:
                    if self._api_trigger(f"/torrents/delete/{tid_or_hash}?files=false", timeout=2.5):
                        log(f"Cleaned aborted Elementum torrent: {tid_or_hash}", level="info")
                elif t.get("status") != "Paused":
                    if self._api_trigger(f"/torrents/pause/{tid_or_hash}"):
                        log(f"Paused aborted Elementum torrent: {tid_or_hash}", level="info")

    def _start_elementum_watchdog(
        self,
        target_hash: str,
        poll_interval: float = 1.0,
        zero_rate_stall_secs: float = 45.0,
        zero_seed_stall_secs: float = 35.0,
        metadata_grace_secs: float = 30.0,
    ):
        """
        Monitor Elementum during /play resolution:
        1) Auto-resume if stale .fastresume triggers torrent_paused_alert ('Paused (0.00%)').
        2) Detect dead/stalled swarms (0 B/s at 0% progress beyond threshold) and abort/clean
           the torrent so Elementum unblocks cleanly, while granting metadata_grace_secs while
           still in 'Finding peers'/'Allocating' so cold magnets are not aborted mid-resolution.
        """
        stop_event = threading.Event()
        stalled_event = threading.Event()
        target_norm = (target_hash or "").lower()

        def _watch():
            resumes_sent = 0
            zero_streak = 0.0
            finding_elapsed = 0.0
            while not stop_event.wait(poll_interval):
                torrents = self._api_get_json("/torrents/list", timeout=1.2)
                if not isinstance(torrents, list):
                    continue
                for t in torrents:
                    tid = str(t.get("id") or "").lower()
                    thash = str(t.get("info_hash") or tid).lower()
                    if not (tid or thash):
                        continue
                    matches = (not target_norm) or (tid == target_norm) or (thash == target_norm)
                    if not matches:
                        continue
                    tid_or_hash = tid or thash
                    status = str(t.get("status") or "")
                    if status == "Paused" and resumes_sent < 3:
                        if self._api_trigger(f"/torrents/resume/{tid_or_hash}"):
                            resumes_sent += 1
                            zero_streak = 0.0
                            log(
                                f"Auto-resumed Elementum torrent stuck in Paused state (fastresume): {tid_or_hash}",
                                level="info",
                            )
                        break

                    try:
                        dl_rate = float(t.get("download_rate") or 0)
                        progress = float(t.get("progress") or 0)
                        seeders = int(t.get("seeders") or 0)
                    except (TypeError, ValueError):
                        dl_rate, progress, seeders = 0.0, 0.0, 0

                    if status in ("Finding peers", "Allocating") and dl_rate <= 0.0 and progress <= 0.0:
                        finding_elapsed += poll_interval
                        if finding_elapsed < metadata_grace_secs:
                            break

                    active_states = ("Downloading", "Buffering", "Finding peers", "Allocating", "Paused")
                    if status in active_states and progress <= 0.0 and dl_rate <= 0.0:
                        zero_streak += poll_interval
                        limit = zero_seed_stall_secs if seeders <= 0 else zero_rate_stall_secs
                        if zero_streak >= limit:
                            log(
                                f"Elementum stall detected (0 B/s for {zero_streak:.1f}s, seeders={seeders}); "
                                f"aborting torrent {tid_or_hash}",
                                level="warning",
                            )
                            self._cleanup_aborted_torrent(tid_or_hash)
                            stalled_event.set()
                            return
                    else:
                        zero_streak = 0.0
                        finding_elapsed = 0.0
                    break

        t = threading.Thread(target=_watch, name="s4k-elem-watchdog", daemon=True)
        t.start()
        return stop_event, stalled_event, t

    def resolve(self, release: StreamRelease) -> PlaybackResult:
        uri = release.magnet_uri or release.url
        if not uri:
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error="Release no tiene magnet ni URL válida para Elementum",
            )

        # Sanitize URI to guarantee no raw control characters or multiline parameters
        if hasattr(release, "_clean_magnet_string") and uri.startswith("magnet:?"):
            uri = release._clean_magnet_string(uri)
        else:
            from resources.lib.mediacore.models import StreamRelease as SR
            if uri.startswith("magnet:?"):
                uri = SR._clean_magnet_string(uri)

        target_hash = self._extract_target_hash(release, uri)

        try:
            from resources.lib import dependencies
            dependencies.ensure_elementum_config()
            dependencies.cleanup_elementum_fastresume(target_hash)
            dependencies.ensure_elementum_storage_space(release.size_bytes)
        except Exception:
            pass

        if not self.is_alive():
            if not self._try_recover():
                return PlaybackResult(
                    success=False,
                    provider=self.name,
                    title=release.title,
                    error="Elementum no está instalado o su daemon no responde",
                )

        self._prepare_torrents(target_hash)

        encoded = urllib.parse.quote(uri, safe="")
        play_url = f"{ELEMENTUM_API_BASE}/play?uri={encoded}"
        if release.file_idx is not None:
            play_url += f"&oindex={release.file_idx}"

        opener = urllib.request.build_opener(NoRedirectHandler())
        opener.addheaders = [("User-Agent", "plugin.video.elementum")]

        log(f"Resolving stream via Elementum daemon: {play_url[:120]}...", level="info")
        stop_event, stalled_event, _watch_thread = self._start_elementum_watchdog(target_hash)

        try:
            # Allow up to 240s so active Elementum buffering is never interrupted at 98%
            res = opener.open(play_url, timeout=240)
            if res:
                loc = res.headers.get("Location") or ""
                # Must be a direct stream URL (starts with http and contains /files/)
                if loc and loc.startswith("http") and "/files/" in loc:
                    log(f"Elementum resolved direct stream: {loc}", level="info")
                    return PlaybackResult(
                        success=True,
                        url=loc,
                        provider=self.name,
                        title=release.title,
                        message="Reproduciendo con Elementum",
                    )
                try:
                    res.read(512)
                except Exception:
                    pass
            # HTTP 200 without /files/ redirect means Elementum buffering was cancelled or stalled.
            # Do NOT re-launch plugin://plugin.video.elementum/play (that forces a duplicate buffering popup).
            was_stalled = stalled_event.is_set()
            log(
                "Elementum stalled (0 B/s timeout); stream aborted."
                if was_stalled
                else "Elementum buffering cancelled or aborted (no stream redirect returned).",
                level="warning" if was_stalled else "info",
            )
            self._cleanup_aborted_torrent(target_hash)
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error=(
                    "Torrent atascado sin descarga (0 B/s). Elige otro enlace."
                    if was_stalled
                    else "Buffering cancelado o no se recibió flujo de Elementum"
                ),
                cancelled_by_user=not was_stalled,
                stalled=was_stalled,
            )
        except urllib.error.HTTPError as he:
            # Elementum sends 302 Found redirect when buffering reaches 100%
            if he.code in (301, 302, 303, 307):
                loc = he.headers.get("Location") or ""
                if loc and loc.startswith("http") and "/files/" in loc:
                    log(f"Elementum resolved direct stream via HTTP {he.code}: {loc}", level="info")
                    return PlaybackResult(
                        success=True,
                        url=loc,
                        provider=self.name,
                        title=release.title,
                        message="Reproduciendo con Elementum",
                    )
            log(f"Elementum daemon resolve HTTP error {he.code}: {he}", level="warning")
            self._cleanup_aborted_torrent(target_hash)
            if stalled_event.is_set():
                return PlaybackResult(
                    success=False,
                    provider=self.name,
                    title=release.title,
                    error="Torrent atascado sin descarga (0 B/s). Elige otro enlace.",
                    stalled=True,
                )
            plugin_url = f"plugin://plugin.video.elementum/play?uri={encoded}"
            if release.file_idx is not None:
                plugin_url += f"&oindex={release.file_idx}"
            return PlaybackResult(
                success=True,
                url=plugin_url,
                provider=self.name,
                title=release.title,
                message="Reproduciendo con Elementum",
            )
        except Exception as e:
            if stalled_event.is_set() or "timed out" in str(e).lower():
                log(f"Elementum stalled and aborted: {e}", level="warning")
                self._cleanup_aborted_torrent(target_hash)
                return PlaybackResult(
                    success=False,
                    provider=self.name,
                    title=release.title,
                    error="Torrent atascado sin descarga (0 B/s). Elige otro enlace.",
                    stalled=True,
                )
            log(f"Elementum daemon resolve ended: {e}. Falling back to native plugin URL...", level="info")
            # Secondary fallback: invoke native Elementum plugin URL directly in Kodi
            plugin_url = f"plugin://plugin.video.elementum/play?uri={encoded}"
            if release.file_idx is not None:
                plugin_url += f"&oindex={release.file_idx}"
            return PlaybackResult(
                success=True,
                url=plugin_url,
                provider=self.name,
                title=release.title,
                message="Reproduciendo con Elementum",
            )
        finally:
            stop_event.set()

        return PlaybackResult(
            success=False,
            provider=self.name,
            title=release.title,
            error="Elementum no retornó URL de reproducción",
        )
