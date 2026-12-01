"""
TorrServer Playback Provider
Direct HTTP RAM streaming via TorrServer MatriX endpoint.
Priority engine for low-resource devices (Android TV, TV Boxes, FireStick).
"""

import json
import re
import socket
import time
import urllib.error
import urllib.request
import urllib.parse
from typing import Optional

from resources.lib.mediacore.models import StreamRelease, PlaybackResult
from resources.lib.mediacore.playback.base import BasePlaybackProvider
from resources.lib.config import Config
from resources.lib.logger import log


class TorrServerProvider(BasePlaybackProvider):
    name = "TorrServer"
    priority = 1  # Primary engine

    def __init__(self, sleep_fn=None):
        self._sleep = sleep_fn or time.sleep

    def _remove_torrent(self, base_api_url: str, headers: dict, info_hash: str) -> None:
        if not info_hash:
            return
        try:
            rem_payload = json.dumps({"action": "rem", "hash": info_hash}).encode("utf-8")
            req = urllib.request.Request(f"{base_api_url}/torrents", data=rem_payload, headers=headers)
            with urllib.request.urlopen(req, timeout=1.5) as _resp:
                pass
        except Exception:
            pass

    def _get_torrent_stats(self, base_api_url: str, headers: dict, info_hash: str) -> Optional[dict]:
        if not info_hash or not base_api_url:
            return None
        try:
            payload = json.dumps({"action": "get", "hash": info_hash}).encode("utf-8")
            req = urllib.request.Request(f"{base_api_url}/torrents", data=payload, headers=headers)
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _probe_front_bytes(
        self,
        stream_url: str,
        auth_header: Optional[str] = None,
        want_bytes: int = 65536,
        max_wait_s: float = 20.0,
        max_preload_wait_s: float = 60.0,
        info_hash: Optional[str] = None,
        base_api_url: Optional[str] = None,
        api_headers: Optional[dict] = None,
        on_progress=None,
        cancel_event=None,
    ) -> int:
        """
        Verify TorrServer delivers initial bytes before handing the HTTP URL to Kodi CVideoPlayer.
        TorrServer MatriX blocks `/stream/...&play` until its configured PreloadCache completes,
        so we hold continuous timeouts (up to 16s per read) and extend wait while `download_speed > 0`
        or `preloaded_bytes` increases instead of killing active 1-4 MB/s preloads prematurely.
        """
        start_ts = time.monotonic()
        deadline = start_ts + max_wait_s
        hard_deadline = start_ts + max(max_wait_s, max_preload_wait_s)
        got_bytes = 0
        last_preloaded = -1
        while got_bytes < want_bytes and time.monotonic() < min(deadline, hard_deadline):
            if cancel_event is not None and cancel_event.is_set():
                return got_bytes
            effective_end = min(deadline, hard_deadline)
            remaining = max(4.0, min(16.0, max(4.0, effective_end - time.monotonic())))
            hdrs = {
                "User-Agent": "Kodi",
                "Range": f"bytes={got_bytes}-{want_bytes - 1}",
            }
            if auth_header:
                hdrs["Authorization"] = auth_header
            try:
                req = urllib.request.Request(stream_url, headers=hdrs)
                with urllib.request.urlopen(req, timeout=remaining) as resp:
                    cr = str(resp.headers.get("Content-Range") or "")
                    while got_bytes < want_bytes:
                        if cancel_event is not None and cancel_event.is_set():
                            return got_bytes
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        got_bytes += len(chunk)
                        if on_progress is not None:
                            pct = min(84, 62 + int((got_bytes * 22) / max(1, want_bytes)))
                            on_progress(pct, f"Cargando buffer TorrServer ({got_bytes // 1024} KB)...")
                        if got_bytes >= 32768:
                            return got_bytes
                        if "/" in cr:
                            tot_s = cr.rsplit("/", 1)[-1].strip()
                            if tot_s.isdigit() and got_bytes >= int(tot_s):
                                return got_bytes
                    if got_bytes > 0:
                        return got_bytes
            except urllib.error.HTTPError as he:
                if he.code in (404, 410):
                    return 0
            except Exception:
                pass
            if cancel_event is not None and cancel_event.is_set():
                return got_bytes

            if info_hash and base_api_url:
                st = self._get_torrent_stats(base_api_url, api_headers or {"User-Agent": "Kodi", "Content-Type": "application/json"}, info_hash)
                if st:
                    try:
                        preloaded = int(st.get("preloaded_bytes") or 0)
                    except (TypeError, ValueError):
                        preloaded = 0
                    try:
                        preload_sz = int(st.get("preload_size") or 0)
                    except (TypeError, ValueError):
                        preload_sz = 0
                    try:
                        dl_speed = float(st.get("download_speed") or 0.0)
                    except (TypeError, ValueError):
                        dl_speed = 0.0
                    active_peers = int(st.get("active_peers") or 0)
                    is_progressing = (
                        dl_speed > 0.0
                        or preloaded > max(0, last_preloaded)
                        or (preloaded > 0 and active_peers > 0)
                    )
                    if preloaded > last_preloaded:
                        last_preloaded = preloaded
                    if is_progressing:
                        # TorrServer is actively filling PreloadCache; keep deadline ahead of current time up to hard_deadline
                        deadline = min(hard_deadline, max(deadline, time.monotonic() + 14.0))
                        if on_progress is not None:
                            pct = min(82, 60 + int((preloaded * 20) / preload_sz)) if preload_sz > 0 else 68
                            mb_done = preloaded / (1024 * 1024)
                            mb_tot = preload_sz / (1024 * 1024) if preload_sz > 0 else 0.0
                            spd_mb = dl_speed / (1024 * 1024)
                            if mb_tot > 0.1:
                                on_progress(pct, f"Preloading TorrServer ({mb_done:.1f}/{mb_tot:.1f} MB, {spd_mb:.1f} MB/s)...")
                            elif dl_speed > 0:
                                on_progress(pct, f"Preloading TorrServer ({mb_done:.1f} MB, {spd_mb:.1f} MB/s)...")
            self._sleep(0.35)
        return got_bytes

    @property
    def host(self) -> str:
        return (Config.torrserver_host() or "127.0.0.1").strip()

    @property
    def port(self) -> int:
        try:
            return int(Config.torrserver_port())
        except (ValueError, TypeError):
            return 8090

    @property
    def auth_required(self) -> bool:
        return Config.torrserver_auth()

    @property
    def user(self) -> str:
        return Config.torrserver_user().strip()

    @property
    def password(self) -> str:
        return Config.torrserver_pass()

    def _ensure_lan_bypass(self, host: str):
        """On CoreELEC/Linux, ensures LAN traffic to TorrServer bypasses VPN tunnels."""
        if not host or host in ("127.0.0.1", "localhost", "::1"):
            return
        try:
            import subprocess, shutil
            if shutil.which("ip") is not None:
                parts = host.split(".")
                if len(parts) == 4 and all(p.isdigit() for p in parts):
                    if host.startswith("192.168.") or host.startswith("10.") or host.startswith("172."):
                        subprocess.run(
                            ["ip", "route", "replace", f"{host}/32", "via", "192.168.1.1"],
                            timeout=1,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
        except Exception:
            pass

    def is_alive(self, timeout: Optional[float] = None) -> bool:
        """
        Ultra-fast health probe (< 0.8s).
        Localhost resolves in < 1ms, LAN in max 1.0s.
        """
        h = self.host
        p = self.port
        t = timeout if timeout is not None else (0.5 if h in ("127.0.0.1", "localhost") else 1.0)
        self._ensure_lan_bypass(h)
        try:
            with socket.create_connection((h, p), timeout=t) as s:
                s.settimeout(t)
                s.sendall(b"GET /echo HTTP/1.1\r\nHost: " + h.encode() + b"\r\nConnection: close\r\n\r\n")
                resp = s.recv(512)
                return b"200" in resp or b"MatriX" in resp or b"401" in resp
        except Exception as se:
            log(f"TorrServer probe notice ({h}:{p}): {se}", level="debug")
            return False

    def can_handle(self, release: StreamRelease) -> bool:
        """TorrServer handles any torrent (magnet, infoHash, or .torrent link)."""
        return release.is_torrent

    def resolve(self, release: StreamRelease, on_progress=None, cancel_event=None) -> PlaybackResult:
        """
        Resolves torrent stream via TorrServer MatriX HTTP streaming endpoint.
        Returns PlaybackResult with playable HTTP URL.
        """
        def _prog(pct, msg):
            if on_progress is not None:
                try:
                    on_progress(pct, msg)
                except Exception:
                    pass

        h = self.host
        p = self.port

        _prog(15, f"Conectando con TorrServer ({h}:{p})...")
        # Fast pre-flight check (< 0.8s)
        if not self.is_alive(timeout=0.8):
            log(f"TorrServer at {h}:{p} is unreachable or offline", level="info")
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error=f"TorrServer ({h}:{p}) no está activo o no responde",
            )

        base_api_url = f"http://{h}:{p}"
        headers = {"User-Agent": "Kodi", "Content-Type": "application/json"}
        if self.auth_required and self.user:
            import base64
            cred = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
            headers["Authorization"] = f"Basic {cred}"

        uri = release.magnet_uri or release.url
        info_hash = release.info_hash
        file_idx = release.file_idx
        stream_title = release.title

        # Ensure TorrServer is in RAM streaming mode (only update if UseDisk is True to avoid peer disconnects)
        save_db = Config.download_playback_enabled()
        try:
            get_req = urllib.request.Request(f"{base_api_url}/settings", data=b'{"action":"get"}', headers=headers)
            with urllib.request.urlopen(get_req, timeout=0.8) as g_resp:
                cur_sets = json.loads(g_resp.read().decode())
                if cur_sets.get("UseDisk", False):
                    sets_payload = json.dumps({
                        "action": "set",
                        "sets": {
                            "UseDisk": False,
                            "TorrentsSavePath": "",
                        }
                    }).encode("utf-8")
                    s_req = urllib.request.Request(f"{base_api_url}/settings", data=sets_payload, headers=headers)
                    with urllib.request.urlopen(s_req, timeout=1.0) as s_resp:
                        pass
        except Exception:
            pass

        # Add torrent to TorrServer session (save_to_db=save_db)
        try:
            add_payload = json.dumps({
                "action": "add",
                "link": uri or (f"magnet:?xt=urn:btih:{info_hash}" if info_hash else ""),
                "title": stream_title or "Stream",
                "save_to_db": save_db,
            }).encode("utf-8")
            req = urllib.request.Request(f"{base_api_url}/torrents", data=add_payload, headers=headers)
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                pass
        except Exception as e:
            log(f"TorrServer add session notice: {e}", level="warning")
            return PlaybackResult(
                success=False,
                provider=self.name,
                title=release.title,
                error=f"Error al enviar torrent a TorrServer: {e}",
            )

        best_id = None
        chosen_filename = None
        extra_meta = getattr(release, "extra", {}) or {}
        req_season = extra_meta.get("season")
        req_episode = extra_meta.get("episode")

        # File check from TorrServer (up to 64 attempts x 300ms = ~19s max, breaks immediately once ready)
        got_metadata = False
        if info_hash:
            _prog(35, "Conectando con semillas y metadatos en TorrServer...")
            get_payload = json.dumps({"action": "get", "hash": info_hash}).encode("utf-8")
            for attempt in range(64):
                if cancel_event is not None and cancel_event.is_set():
                    self._remove_torrent(base_api_url, headers, info_hash)
                    return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)
                try:
                    req = urllib.request.Request(f"{base_api_url}/torrents", data=get_payload, headers=headers)
                    with urllib.request.urlopen(req, timeout=1.5) as resp:
                        data = json.loads(resp.read().decode())
                        file_stats = data.get("file_stats") or []
                        if file_stats:
                            got_metadata = True
                            if file_idx is not None and isinstance(file_idx, int) and 0 <= file_idx < len(file_stats):
                                best_id = file_stats[file_idx].get("id")
                                chosen_filename = file_stats[file_idx].get("path", "").replace("\\", "/").split("/")[-1]
                            else:
                                video_exts = (".mkv", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".webm", ".ts", ".m2ts")
                                v_files = [f for f in file_stats if any(f.get("path", "").lower().endswith(ext) for ext in video_exts)]
                                pool = v_files if v_files else file_stats
                                target_file = None
                                if req_season and req_episode and str(req_season).isdigit() and str(req_episode).isdigit():
                                    s_num = int(req_season)
                                    e_num = int(req_episode)
                                    ep_pat = re.compile(
                                        rf"(?:s0*{s_num}\s*e0*{e_num}\b|\b0*{s_num}x0*{e_num}\b)",
                                        re.I,
                                    )
                                    ep_matches = [f for f in pool if ep_pat.search(f.get("path", ""))]
                                    if ep_matches:
                                        target_file = max(ep_matches, key=lambda x: x.get("length", 0))
                                if target_file is None:
                                    target_file = max(pool, key=lambda x: x.get("length", 0))
                                best_id = target_file.get("id")
                                chosen_filename = target_file.get("path", "").replace("\\", "/").split("/")[-1]
                            break
                except Exception:
                    pass
                if attempt % 8 == 7:
                    _prog(min(58, 36 + (attempt // 3)), "Buscando semillas activas en TorrServer...")
                self._sleep(0.3)

            if not got_metadata:
                log(f"TorrServer metadata timeout ({info_hash})", level="warning")
                self._remove_torrent(base_api_url, headers, info_hash)
                return PlaybackResult(
                    success=False,
                    provider=self.name,
                    title=release.title,
                    error="Torrent sin metadatos o sin semillas activas en TorrServer",
                    stalled=True,
                )

        if best_id is None:
            if file_idx is not None and isinstance(file_idx, int):
                best_id = file_idx + 1
            else:
                best_id = 1

        if not chosen_filename:
            safe_name = re.sub(r'[/\\?%*:|"<>]', ".", stream_title or "video").strip()
            if not any(safe_name.lower().endswith(ext) for ext in (".mkv", ".mp4", ".avi", ".ts")):
                safe_name += ".mkv"
            chosen_filename = safe_name

        auth_str = f"{urllib.parse.quote(self.user)}:{urllib.parse.quote(self.password)}@" if self.auth_required and self.user else ""
        encoded_filename = urllib.parse.quote(chosen_filename)
        encoded_link = urllib.parse.quote(uri or f"magnet:?xt=urn:btih:{info_hash}", safe="")
        stream_url = f"http://{auth_str}{h}:{p}/stream/{encoded_filename}?link={encoded_link}&index={best_id}&play"
        probe_url = f"http://{h}:{p}/stream/{encoded_filename}?link={encoded_link}&index={best_id}&play"

        if Config.torrent_preflight_check():
            _prog(60, "Verificando descarga activa en TorrServer...")
            got = self._probe_front_bytes(
                probe_url,
                auth_header=headers.get("Authorization"),
                info_hash=info_hash,
                base_api_url=base_api_url,
                api_headers=headers,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            if cancel_event is not None and cancel_event.is_set():
                self._remove_torrent(base_api_url, headers, info_hash)
                return PlaybackResult(success=False, provider=self.name, title=release.title, cancelled_by_user=True)
            if got <= 0:
                log(f"TorrServer preflight returned 0 bytes ({info_hash or probe_url[:60]})", level="warning")
                self._remove_torrent(base_api_url, headers, info_hash)
                return PlaybackResult(
                    success=False,
                    provider=self.name,
                    title=release.title,
                    error="Torrent sin descarga activa en TorrServer (0 B/s). Elige otro enlace.",
                    stalled=True,
                )

        log(f"TorrServer resolved stream: {probe_url[:120]}...", level="info")
        return PlaybackResult(
            success=True,
            url=stream_url,
            provider=self.name,
            title=chosen_filename,
            message=f"Reproduciendo con TorrServer ({h})",
        )
