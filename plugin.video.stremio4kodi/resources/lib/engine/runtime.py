# -*- coding: utf-8 -*-
"""
Runtime supervisor for the embedded `rivulet-engine` HTTP streaming server.
Supports subprocess execution (Linux/Windows/macOS/permissive Android) and
in-process `ctypes.CDLL` c-shared mode (`librivulet-engine.so` on SELinux Android/FireTV/Google TV).
Pure Python (zero xbmc* imports).
"""
import ipaddress
import json
import os
import shutil
import subprocess
import threading
import time
from urllib.parse import urlparse
import urllib.request

from resources.lib.engine.binary import (
    UnsupportedPlatformError,
    install_binary,
    install_dir,
    no_window_kwargs,
    resolve_binary,
    resolve_library,
)
from resources.lib.logger import log

DEFAULT_EMBEDDED_URL = "http://127.0.0.1:11470"
DEFAULT_HTTP_PORT = 11470
STOP_GRACE_SECONDS = 8.0


def _http_port_from_url(server_url: str, default: int = DEFAULT_HTTP_PORT) -> int:
    try:
        port = urlparse(server_url).port
        return int(port) if port is not None else default
    except (ValueError, AttributeError):
        return default


def loopback_host(server_url: str):
    """Return loopback IP literal if `server_url` is local, else None."""
    try:
        host = urlparse(server_url).hostname
    except (ValueError, AttributeError):
        return None
    if not host:
        return None
    host = host.lower()
    if host == "localhost":
        return "127.0.0.1"
    try:
        addr = ipaddress.ip_address(host)
        return host if addr.is_loopback else None
    except ValueError:
        return None


def bind_address_overlay(server_url: str, extra_env=None):
    """Force BIND_ADDRESS=127.0.0.1 when URL is local so API is never exposed to LAN."""
    extra_env = extra_env or {}
    if extra_env.get("BIND_ADDRESS"):
        return {}
    host = loopback_host(server_url)
    return {"BIND_ADDRESS": host} if host else {}


def probe_alive(base_url: str, timeout: float = 1.2) -> bool:
    """Confirm `rivulet-engine` is listening on `base_url` via /heartbeat or /settings."""
    base = (base_url or "").rstrip("/")
    if not base:
        return False
    for path, kind in (("/heartbeat", "hb"), ("/settings", "st")):
        try:
            req = urllib.request.Request(f"{base}{path}", headers={"User-Agent": "Kodi"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status != 200:
                    continue
                body = json.loads(resp.read(65536).decode("utf-8", errors="ignore"))
                if kind == "hb" and isinstance(body, dict) and body.get("success") is True:
                    return True
                if kind == "st" and isinstance(body, dict) and isinstance(body.get("values"), dict):
                    return True
        except Exception:
            continue
    return False


class ServerProcess:
    """Manages an embedded `rivulet-engine` child process."""

    def __init__(self, binary_path: str, server_url: str, app_path: str, log_path: str, extra_env=None):
        self.binary_path = binary_path
        self.server_url = server_url
        self.app_path = app_path
        self.log_path = log_path
        self.extra_env = extra_env or {}
        self._proc = None
        self._log_fh = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def build_env(self):
        env = os.environ.copy()
        env["APP_PATH"] = self.app_path
        env["HTTP_PORT"] = str(_http_port_from_url(self.server_url))
        env.update(bind_address_overlay(self.server_url, self.extra_env))
        env.update(self.extra_env)
        return env

    def start(self) -> None:
        if self.running:
            return
        os.makedirs(self.app_path, exist_ok=True)
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        self._log_fh = open(self.log_path, "ab")
        self._proc = subprocess.Popen(
            [self.binary_path],
            env=self.build_env(),
            stdin=subprocess.DEVNULL,
            stdout=self._log_fh,
            stderr=subprocess.STDOUT,
            close_fds=True,
            **no_window_kwargs(),
        )

    def stop(self, grace: float = STOP_GRACE_SECONDS) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=2.0)
                except Exception:
                    pass
            except Exception:
                pass
        self._proc = None
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None


class LibraryServer:
    """Runs `librivulet-engine.so` via ctypes in-process on SELinux-enforcing Android/FireOS."""

    def __init__(self, library_path: str, server_url: str, app_path: str, log_path: str, extra_env=None):
        self.library_path = library_path
        self.server_url = server_url
        self.app_path = app_path
        self.log_path = log_path
        self.extra_env = extra_env or {}
        self._lib = None
        self._thread = None
        self._exit_code = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def build_env(self):
        env = {
            "APP_PATH": self.app_path,
            "HTTP_PORT": str(_http_port_from_url(self.server_url)),
        }
        env.update(bind_address_overlay(self.server_url, self.extra_env))
        env.update(self.extra_env)
        return env

    def start(self) -> None:
        if self.running:
            return
        import ctypes

        os.makedirs(self.app_path, exist_ok=True)
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        lib = ctypes.CDLL(self.library_path)
        lib.ServerStart.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.ServerStart.restype = ctypes.c_int
        lib.ServerStop.argtypes = []
        lib.ServerStop.restype = ctypes.c_int
        self._lib = lib

        env_json = json.dumps(self.build_env()).encode("utf-8")
        log_b = self.log_path.encode("utf-8")

        def _run():
            try:
                self._exit_code = self._lib.ServerStart(log_b, env_json)
            except Exception as exc:
                self._exit_code = -1
                log(f"Embedded library ServerStart error: {exc}", level="warning")

        self._thread = threading.Thread(target=_run, name="s4k-embedded-lib", daemon=True)
        self._thread.start()

    def stop(self, grace: float = STOP_GRACE_SECONDS) -> None:
        if self._lib is not None:
            try:
                self._lib.ServerStop()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=grace)
        self._thread = None


class EmbeddedEngineSupervisor:
    """Coordinates installation, startup, health checks, and shutdown of rivulet-engine."""

    MIN_FREE_DISK_FOR_FILE_CACHE = int(1.5 * 1024 * 1024 * 1024)  # 1.5 GiB
    DEFAULT_DISK_CACHE_LIMIT = 2 * 1024 * 1024 * 1024             # 2 GiB cap

    def __init__(self):
        self._lock = threading.Lock()
        self._runner = None
        self._last_error = ""
        self._tuned_urls = set()

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def is_running(self) -> bool:
        return self._runner is not None and self._runner.running

    @classmethod
    def select_storage_policy(cls, cache_root: str, memory_cache_mb: int = 96) -> tuple:
        """
        Decide between disk-backed piece cache (preferred on 1-2 GB RAM TV-Boxes when >=1.5 GiB
        temp storage is free so downloaded pieces are never evicted mid-movie) and pure-RAM ring
        cache (fallback for near-full flash devices like 8 GB sticks).
        Returns `(use_ram_only: bool, disk_cache_bytes: int, ram_cache_bytes: int)`.
        """
        ram_bytes = max(64, int(memory_cache_mb or 96)) * 1024 * 1024
        if cache_root:
            try:
                os.makedirs(cache_root, exist_ok=True)
                free_bytes = shutil.disk_usage(cache_root).free
                if free_bytes >= cls.MIN_FREE_DISK_FOR_FILE_CACHE:
                    disk_cap = min(
                        cls.DEFAULT_DISK_CACHE_LIMIT,
                        max(512 * 1024 * 1024, int(free_bytes * 0.35)),
                    )
                    return False, disk_cap, ram_bytes
            except OSError:
                pass
        return True, 0, ram_bytes

    def _build_env(self, cache_root: str, memory_cache_mb: int = 96):
        use_ram_only, _disk_cap, ram_bytes = self.select_storage_policy(cache_root, memory_cache_mb)
        env = {
            "RIVULET_DISABLE_WEBTORRENT": "true",
            "RIVULET_TORRENT_IDLE_TIMEOUT": "180",
        }
        if use_ram_only:
            env["RIVULET_MEMORY_CACHE_SIZE"] = str(ram_bytes)
        if cache_root:
            env["RIVULET_CACHE_ROOT"] = cache_root
        return env

    def tune_engine_settings(self, base_url: str, disk_cache_bytes: int = DEFAULT_DISK_CACHE_LIMIT, timeout: float = 2.0) -> bool:
        """
        Lift rivulet-engine's conservative 2.5 MB/s soft / 3.5 MB/s hard download throttle
        and increase peer/request limits so 1080p/4K streams and resume seeks never starve.
        """
        base = (base_url or DEFAULT_EMBEDDED_URL).rstrip("/")
        if not base:
            return False
        payload = json.dumps({
            "btDownloadSpeedSoftLimit": 33554432,  # 32 MiB/s
            "btDownloadSpeedHardLimit": 67108864,  # 64 MiB/s
            "btMaxConnections": 100,
            "btMinPeersForStable": 5,
            "btRequestTimeout": 10000,
            "cacheSize": max(0, int(disk_cache_bytes)),
        }).encode("utf-8")
        try:
            req = urllib.request.Request(
                f"{base}/settings",
                data=payload,
                headers={"User-Agent": "Kodi", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp.read(256)
                if 200 <= resp.status < 300:
                    self._tuned_urls.add(base)
                    return True
        except Exception as exc:
            log(f"Embedded engine tuning notice: {exc}", level="debug")
        return False

    def ensure_running(
        self,
        profile_dir: str,
        cache_root: str,
        addon_id: str,
        server_url: str = DEFAULT_EMBEDDED_URL,
        download_if_missing: bool = True,
        memory_cache_mb: int = 96,
        wait_ready_secs: float = 8.0,
        progress_cb=None,
    ) -> bool:
        base = (server_url or DEFAULT_EMBEDDED_URL).rstrip("/")
        app_path = cache_root or (os.path.join(profile_dir, "embedded_engine_data") if profile_dir else "")
        _ram_only, disk_cap, _ram_b = self.select_storage_policy(app_path, memory_cache_mb)

        if probe_alive(base, timeout=0.8):
            if base not in self._tuned_urls:
                self.tune_engine_settings(base, disk_cache_bytes=disk_cap)
            return True

        with self._lock:
            if probe_alive(base, timeout=0.8):
                if base not in self._tuned_urls:
                    self.tune_engine_settings(base, disk_cache_bytes=disk_cap)
                return True

            if self.is_running:
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if probe_alive(base, timeout=0.5):
                        self.tune_engine_settings(base, disk_cache_bytes=disk_cap)
                        return True
                    time.sleep(0.25)

            dest_dir = install_dir(profile_dir, addon_id)
            bin_path = resolve_binary(dest_dir)
            lib_path = resolve_library(dest_dir)

            if not bin_path and not lib_path:
                if not download_if_missing:
                    self._last_error = "Motor Integrado no instalado"
                    return False
                try:
                    log(f"Installing embedded rivulet-engine into {dest_dir}...", level="info")
                    bin_path = install_binary(dest_dir, progress_cb=progress_cb)
                except UnsupportedPlatformError as exc:
                    lib_path = resolve_library(dest_dir)
                    if not lib_path:
                        self._last_error = str(exc)
                        log(f"Embedded engine unsupported platform: {exc}", level="warning")
                        return False
                except Exception as exc:
                    self._last_error = str(exc)
                    log(f"Embedded engine download error: {exc}", level="error")
                    return False
                bin_path = bin_path or resolve_binary(dest_dir)
                lib_path = lib_path or resolve_library(dest_dir)

            log_path = os.path.join(profile_dir, "embedded_engine.log")
            extra_env = self._build_env(cache_root=app_path, memory_cache_mb=memory_cache_mb)

            started = False
            if bin_path:
                proc = ServerProcess(bin_path, base, app_path, log_path, extra_env=extra_env)
                try:
                    proc.start()
                    self._runner = proc
                    started = True
                except OSError as exc:
                    log(f"Subprocess start blocked ({exc}); trying shared library mode...", level="warning")

            if not started and lib_path:
                try:
                    srv = LibraryServer(lib_path, base, app_path, log_path, extra_env=extra_env)
                    srv.start()
                    self._runner = srv
                    started = True
                except Exception as exc:
                    self._last_error = str(exc)
                    log(f"LibraryServer start failed: {exc}", level="error")
                    return False

            if not started:
                self._last_error = "No se pudo iniciar el Motor Integrado"
                return False

            deadline = time.monotonic() + max(1.0, float(wait_ready_secs))
            while time.monotonic() < deadline:
                if probe_alive(base, timeout=0.6):
                    self._last_error = ""
                    self.tune_engine_settings(base, disk_cache_bytes=disk_cap)
                    log(f"Embedded engine online at {base} (ram_only={_ram_only}, disk_cap={disk_cap})", level="info")
                    return True
                if not self.is_running:
                    break
                time.sleep(0.25)

            self._last_error = "Motor Integrado no respondio a tiempo"
            alive = probe_alive(base, timeout=0.6)
            if alive:
                self.tune_engine_settings(base, disk_cache_bytes=disk_cap)
            return alive

    def remove_torrent(self, info_hash: str, server_url: str = DEFAULT_EMBEDDED_URL) -> bool:
        if not info_hash:
            return False
        base = (server_url or DEFAULT_EMBEDDED_URL).rstrip("/")
        try:
            req = urllib.request.Request(f"{base}/{info_hash.lower()}/remove", headers={"User-Agent": "Kodi"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                resp.read(64)
                return 200 <= resp.status < 300
        except Exception:
            return False

    def stop(self) -> None:
        with self._lock:
            if self._runner is not None:
                try:
                    self._runner.stop()
                except Exception:
                    pass
                self._runner = None


_SUPERVISOR = EmbeddedEngineSupervisor()


def get_supervisor() -> EmbeddedEngineSupervisor:
    """Return process-wide singleton EmbeddedEngineSupervisor."""
    return _SUPERVISOR
