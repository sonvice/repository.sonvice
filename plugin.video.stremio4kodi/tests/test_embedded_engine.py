# -*- coding: utf-8 -*-
import hashlib
import http.server
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class _FakeEngineHandler(http.server.BaseHTTPRequestHandler):
    files_payload = []
    front_bytes = b""
    removed_hashes = []

    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path == "/heartbeat":
            body = b'{"success":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path.endswith("/remove"):
            ih = self.path.strip("/").split("/")[0]
            self.__class__.removed_hashes.append(ih)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
            return

        if self.path.startswith("/" + "a" * 40 + "/"):
            data = self.__class__.front_bytes
            if not data:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes 0-{len(data) - 1}/{len(data)}")
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.path.endswith("/create"):
            body = json.dumps({"files": self.__class__.files_payload}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class TestEmbeddedEngine(unittest.TestCase):
    def test_engine_package_has_zero_xbmc_imports(self):
        eng_dir = os.path.join(ADDON_ROOT, "resources", "lib", "engine")
        for fname in os.listdir(eng_dir):
            if not fname.endswith(".py"):
                continue
            path = os.path.join(eng_dir, fname)
            with open(path, "r", encoding="utf-8") as fh:
                src = fh.read()
            for line in src.splitlines():
                s = line.strip()
                if s.startswith("#"):
                    continue
                self.assertNotRegex(s, r"^(import|from)\s+xbmc", f"Forbidden xbmc* import in {path}: {s}")

    def test_settings_xml_puts_integrado_first_and_default(self):
        settings_xml = os.path.join(ADDON_ROOT, "resources", "settings.xml")
        root = ET.parse(settings_xml).getroot()
        eng = next(s for s in root.findall(".//setting") if s.get("id") == "torrent_engine")
        self.assertEqual(eng.get("default"), "Integrado")
        self.assertTrue(eng.get("values", "").startswith("Integrado|"))

    def test_binary_install_verifies_sha256_and_extracts_binary_and_android_so(self):
        from resources.lib.engine import binary

        with tempfile.TemporaryDirectory() as tmp:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                bin_info = tarfile.TarInfo("rivulet-engine")
                bin_bytes = b"#!/bin/sh\necho ok\n"
                bin_info.size = len(bin_bytes)
                tf.addfile(bin_info, io.BytesIO(bin_bytes))

                so_info = tarfile.TarInfo("librivulet-engine.so")
                so_bytes = b"ELF_FAKE_SHARED_LIB"
                so_info.size = len(so_bytes)
                tf.addfile(so_info, io.BytesIO(so_bytes))

            archive_bytes = buf.getvalue()
            good_sha = hashlib.sha256(archive_bytes).hexdigest()

            with patch.object(binary, "platform_key", return_value=("Linux", "x86_64")), \
                 patch.object(binary, "PINNED_SHA256", {("Linux", "x86_64"): good_sha}), \
                 patch.object(binary, "_apple_mobile_os", return_value=None):

                def fake_download(_url, dest_path, progress_cb=None, sleep_fn=None):
                    with open(dest_path, "wb") as fh:
                        fh.write(archive_bytes)
                    if progress_cb:
                        progress_cb(len(archive_bytes), len(archive_bytes))
                    return good_sha

                with patch.object(binary, "_download_to_file", side_effect=fake_download):
                    out_bin = binary.install_binary(tmp, verify_exec=False)
                    self.assertTrue(os.path.isfile(out_bin))
                    self.assertIsNotNone(binary.resolve_library(tmp))
                    self.assertEqual(binary.installed_tag(tmp), binary.SERVER_TAG)

                # Tampered checksum must fail cleanly and not leave corrupt binary behind
                tampered_dir = os.path.join(tmp, "bad")
                with patch.object(binary, "_download_to_file", return_value="0" * 64):
                    with self.assertRaises(binary.DownloadError):
                        binary.install_binary(tampered_dir, verify_exec=False)
                    self.assertIsNone(binary.resolve_binary(tampered_dir))

    def test_android_install_dir_prefers_writable_private_data_dir(self):
        from resources.lib.engine import binary

        fake_profile = "/storage/emulated/0/Android/data/org.xbmc.kodi/files/.kodi/userdata/addon_data/plugin.video.stremio4kodi"
        with patch.dict(os.environ, {"ANDROID_ROOT": "/system"}, clear=False):
            dirs = binary.android_bin_dirs(fake_profile, "plugin.video.stremio4kodi")
            self.assertEqual(
                dirs[0],
                "/data/user/0/org.xbmc.kodi/files/plugin.video.stremio4kodi/bin",
            )
            with patch("os.path.isdir", side_effect=lambda p: p == "/data/user/0/org.xbmc.kodi/files"), \
                 patch("os.access", return_value=True):
                self.assertEqual(binary.install_dir(fake_profile, "plugin.video.stremio4kodi"), dirs[0])

    def test_bind_address_overlay_and_library_server_lifecycle(self):
        from resources.lib.engine import runtime

        self.assertEqual(runtime.bind_address_overlay("http://127.0.0.1:11470"), {"BIND_ADDRESS": "127.0.0.1"})
        self.assertEqual(runtime.bind_address_overlay("http://192.168.1.25:11470"), {})

        started_evt = threading.Event()
        stop_evt = threading.Event()

        class _FakeLib:
            class _Fn:
                argtypes = None
                restype = None

            def __init__(self):
                self.ServerStart = self._Fn()
                self.ServerStop = self._Fn()
                self.ServerStart = lambda _log, _env: (started_evt.set(), stop_evt.wait(2.0), 0)[-1]
                self.ServerStop = lambda: (stop_evt.set(), 0)[-1]

        fake_lib = _FakeLib()
        with tempfile.TemporaryDirectory() as tmp, \
             patch("ctypes.CDLL", return_value=fake_lib):
            srv = runtime.LibraryServer("/fake/librivulet-engine.so", "http://127.0.0.1:11470", tmp, os.path.join(tmp, "srv.log"))
            srv.start()
            self.assertTrue(started_evt.wait(1.5))
            self.assertTrue(srv.running)
            srv.stop(grace=2.0)
            self.assertFalse(srv.running)

    def test_embedded_provider_resolves_season_episode_and_handles_cold_stall(self):
        _FakeEngineHandler.files_payload = [
            {"path": "Show/Show.S01E01.mkv", "length": 500_000_000},
            {"path": "Show/Show.S01E02.mkv", "length": 520_000_000},
        ]
        _FakeEngineHandler.front_bytes = b"X" * 40960
        _FakeEngineHandler.removed_hashes = []

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeEngineHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base_url = f"http://127.0.0.1:{port}"
            with install_kodi_stubs(
                reload=(
                    "resources.lib.compat",
                    "resources.lib.config",
                    "resources.lib.cache",
                    "resources.lib.dependencies",
                    "resources.lib.mediacore.playback.embedded",
                    "resources.lib.mediacore.playback.manager",
                ),
                settings={"torrent_engine": "Integrado", "embedded_engine_url": base_url},
            ) as ctx:
                from resources.lib.mediacore.models import StreamRelease

                # check_engines_prompt must NOT prompt to install Elementum when Integrado is selected
                with patch("xbmcgui.Dialog.select", side_effect=AssertionError("Should not prompt Elementum")):
                    ctx.dependencies.check_engines_prompt()

                db_path = os.path.join(ctx.env.profile_dir, "test_emb.db")
                cache = ctx.cache.CacheDB(db_path=db_path)
                pm = ctx.manager.PlaybackManager(cache=cache)
                self.assertEqual(pm.get_preferred_engine(), "Integrado")

                rel = StreamRelease(
                    title="Show S01E02",
                    info_hash="a" * 40,
                    url=f"magnet:?xt=urn:btih:{'a' * 40}&tr=udp://tracker.opentrackr.org:1337/announce",
                    extra={"season": 1, "episode": 2},
                )
                res = pm.resolve(rel, confirm_p2p=lambda: True)
                self.assertTrue(res.success)
                self.assertEqual(res.provider, "Integrado")
                self.assertIn(f"/{'a' * 40}/1", res.url)

                # Continuous probe timeout >= 15s (not 6s cuts) and out-of-range fileIdx falls back to episode match
                seen_stream_timeouts = []
                orig_urlopen = __import__("urllib.request").request.urlopen

                def spy_urlopen(req, timeout=None, *a, **kw):
                    url_s = getattr(req, "full_url", str(req))
                    if f"/{'a' * 40}/" in url_s and "/create" not in url_s and "/remove" not in url_s:
                        seen_stream_timeouts.append(timeout)
                    return orig_urlopen(req, timeout=timeout, *a, **kw)

                rel_oob = StreamRelease(
                    title="Show S01E02",
                    info_hash="a" * 40,
                    file_idx=99,
                    url=f"magnet:?xt=urn:btih:{'a' * 40}",
                    extra={"season": 1, "episode": 2},
                )
                with patch("urllib.request.urlopen", side_effect=spy_urlopen):
                    res_oob = pm.resolve(rel_oob, confirm_p2p=lambda: True)
                self.assertTrue(res_oob.success)
                self.assertIn(f"/{'a' * 40}/1", res_oob.url)
                self.assertGreaterEqual(seen_stream_timeouts[0], 15.0)

                # Cold torrent with 0 front bytes should clean up via /remove and report stalled
                _FakeEngineHandler.front_bytes = b""
                emb = ctx.embedded.EmbeddedEngineProvider(base_url=base_url, ensure_running_fn=lambda: True, sleep_fn=lambda _s: None)
                dead_res = emb.resolve(rel)
                self.assertFalse(dead_res.success)
                self.assertTrue(dead_res.stalled)
                self.assertIn("a" * 40, _FakeEngineHandler.removed_hashes)

                # Progress callback and immediate cancel_event abort
                _FakeEngineHandler.front_bytes = b"X" * 40960
                prog_updates = []
                res_ok = emb.resolve(rel, on_progress=lambda pct, msg: prog_updates.append((pct, msg)))
                self.assertTrue(res_ok.success)
                self.assertGreaterEqual(len(prog_updates), 4)

                cancel_evt = threading.Event()
                cancel_evt.set()
                res_cancel = emb.resolve(rel, cancel_event=cancel_evt)
                self.assertFalse(res_cancel.success)
                self.assertTrue(res_cancel.cancelled_by_user)
                cache.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_launch_stream_shows_cancellable_progress_and_aborts_cleanly(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui_async",
                "resources.lib.ui",
                "resources.lib.router",
                "resources.lib.routes.common",
            ),
            settings={"torrent_engine": "Integrado", "resume_enabled": "false", "subs_auto_download": "false", "tmdb_enabled": "false"},
        ) as ctx:
            r = ctx.router.Router()
            r.base_url = "plugin://plugin.video.stremio4kodi/"
            r.params = {}

            prog_log = []
            cancel_flags = []

            def fake_resolve(stream, on_progress=None, cancel_event=None):
                if on_progress:
                    on_progress(45, "Cargando semillas...")
                cancel_flags.append(cancel_event.is_set() if cancel_event else None)
                return "http://127.0.0.1:11470/" + ("a" * 40) + "/0"

            r.resolver.resolve = fake_resolve

            launched = ctx.common.launch_stream(
                r,
                {"title": "Test Movie", "infoHash": "a" * 40},
                "tt1234567",
                "movie",
                "Test Movie",
            )
            self.assertTrue(launched)
            self.assertEqual(cancel_flags, [False])
            self.assertEqual(len(ctx.env.played_urls), 1)
            self.assertTrue(ctx.env.progress_events)
            r.cache.close()

        # Cancelling inside DialogProgress must set cancel_event and NOT launch player
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui_async",
                "resources.lib.ui",
                "resources.lib.router",
                "resources.lib.routes.common",
            ),
            settings={"torrent_engine": "Integrado", "resume_enabled": "false", "subs_auto_download": "false", "tmdb_enabled": "false"},
            progress_cancel_after=True,
        ) as ctx:
            r = ctx.router.Router()
            r.base_url = "plugin://plugin.video.stremio4kodi/"
            r.params = {}
            cancel_flags = []

            def blocking_resolve(stream, on_progress=None, cancel_event=None):
                if cancel_event:
                    cancel_event.wait(0.8)
                cancel_flags.append(cancel_event.is_set() if cancel_event else False)
                return None

            r.resolver.resolve = blocking_resolve
            launched_cancel = ctx.common.launch_stream(
                r,
                {"title": "Test Cancel", "infoHash": "b" * 40},
                "tt1234567",
                "movie",
                "Test Cancel",
            )
            self.assertFalse(launched_cancel)
            self.assertEqual(ctx.env.played_urls, [])
            self.assertEqual(cancel_flags, [True])
            r.cache.close()

    def test_launch_stream_error_notifies_without_nameerror(self):
        from resources.lib.mediacore.models import PlaybackResult

        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui_async",
                "resources.lib.ui",
                "resources.lib.router",
                "resources.lib.routes.common",
            ),
            settings={"torrent_engine": "Integrado", "resume_enabled": "false", "subs_auto_download": "false", "tmdb_enabled": "false"},
        ) as ctx:
            r = ctx.router.Router()
            r.base_url = "plugin://plugin.video.stremio4kodi/"
            r.params = {}
            r.resolver.last_result = PlaybackResult(
                success=False,
                provider="Integrado",
                title="Test Fail",
                error="Torrent sin descarga activa (0 B/s). Elige otro enlace.",
            )
            r.resolver.resolve = lambda stream, on_progress=None, cancel_event=None: None

            launched = ctx.common.launch_stream(
                r,
                {"title": "Test Fail", "infoHash": "c" * 40},
                "tt1234567",
                "movie",
                "Test Fail",
            )
            self.assertFalse(launched)
            self.assertTrue(any("0 B/s" in str(n) for n in ctx.env.notifications))
            r.cache.close()

    def test_embedded_provider_warms_eof_moov_box_on_non_faststart_mp4(self):
        import struct

        total_size = 5_000_000
        ftyp_sz = 36
        free_sz = 1_500_000
        mdat_off = ftyp_sz + free_sz
        moov_sz = 600_000
        moov_off = total_size - moov_sz
        mdat_sz = moov_off - mdat_off

        ftyp_hdr = struct.pack(">I4s", ftyp_sz, b"ftyp") + b"mp42" + b"\x00" * 24
        free_hdr = struct.pack(">I4s", free_sz, b"free")
        mdat_hdr = struct.pack(">I4sQ", 1, b"mdat", mdat_sz)
        moov_hdr = struct.pack(">I4s", moov_sz, b"moov")

        recorded_ranges = []

        class _RangeMp4Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                body = json.dumps({"files": [{"path": "Movie.2026.1080p.mp4", "length": total_size}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/heartbeat":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"success":true}')
                    return
                rng = self.headers.get("Range", "bytes=0-65535")
                spec = rng.replace("bytes=", "").strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str)
                end = int(e_str) if e_str else total_size - 1
                end = min(total_size - 1, end)
                recorded_ranges.append((start, end))

                span = end - start + 1
                buf = bytearray(b"\x00" * span)

                def _overlay(off, patch):
                    if off + len(patch) <= start or off > end:
                        return
                    for i, b_val in enumerate(patch):
                        pos = off + i
                        if start <= pos <= end:
                            buf[pos - start] = b_val

                _overlay(0, ftyp_hdr)
                _overlay(ftyp_sz, free_hdr)
                _overlay(mdat_off, mdat_hdr)
                _overlay(moov_off, moov_hdr)

                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
                self.send_header("Content-Length", str(len(buf)))
                self.end_headers()
                self.wfile.write(bytes(buf))

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeMp4Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base_url = f"http://127.0.0.1:{port}"
            with install_kodi_stubs(
                reload=(
                    "resources.lib.compat",
                    "resources.lib.config",
                    "resources.lib.mediacore.playback.embedded",
                ),
                settings={"torrent_engine": "Integrado", "embedded_engine_url": base_url},
            ) as ctx:
                from resources.lib.mediacore.models import StreamRelease

                emb = ctx.embedded.EmbeddedEngineProvider(base_url=base_url, ensure_running_fn=lambda: True, sleep_fn=lambda _s: None)
                rel = StreamRelease(title="Movie 2026 MP4", info_hash="d" * 40, url=f"magnet:?xt=urn:btih:{'d' * 40}")
                prog = []
                res = emb.resolve(rel, on_progress=lambda pct, msg: prog.append((pct, msg)))
                self.assertTrue(res.success)
                # Must have walked free -> mdat -> moov and pre-warmed EOF moov range
                self.assertTrue(any(s >= moov_off and e <= total_size - 1 for s, e in recorded_ranges), recorded_ranges)
                self.assertTrue(any("MP4" in msg for _, msg in prog), prog)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_platform_key_detects_32bit_userspace_on_64bit_aarch64_kernel(self):
        from resources.lib.engine import binary

        with patch("platform.system", return_value="Linux"), \
             patch("platform.machine", return_value="aarch64"), \
             patch.object(binary, "_is_android", return_value=False), \
             patch.object(binary, "_is_32bit_userspace", return_value=True):
            self.assertEqual(binary.platform_key(), ("Linux", "armv7"))

        with patch("platform.system", return_value="Linux"), \
             patch("platform.machine", return_value="aarch64"), \
             patch.object(binary, "_is_android", return_value=False), \
             patch.object(binary, "_is_32bit_userspace", return_value=False):
            self.assertEqual(binary.platform_key(), ("Linux", "arm64"))

    def test_storage_policy_speed_tuning_and_resume_offset_warming(self):
        from collections import namedtuple
        from resources.lib.engine import runtime

        _Usage = namedtuple("usage", ["total", "used", "free"])
        sup = runtime.EmbeddedEngineSupervisor()

        with tempfile.TemporaryDirectory() as tmp:
            # >= 1.5 GiB free -> disk piece cache (RIVULET_MEMORY_CACHE_SIZE omitted so pieces don't evict mid-movie)
            with patch("shutil.disk_usage", return_value=_Usage(16 * 1024**3, 10 * 1024**3, 6 * 1024**3)):
                env_disk = sup._build_env(tmp, memory_cache_mb=48)
                self.assertNotIn("RIVULET_MEMORY_CACHE_SIZE", env_disk)

            # < 1.5 GiB free -> RAM ring cache with >= 64 MiB floor
            with patch("shutil.disk_usage", return_value=_Usage(8 * 1024**3, 7 * 1024**3, 500 * 1024**2)):
                env_ram = sup._build_env(tmp, memory_cache_mb=48)
                self.assertIn("RIVULET_MEMORY_CACHE_SIZE", env_ram)
                self.assertGreaterEqual(int(env_ram["RIVULET_MEMORY_CACHE_SIZE"]), 64 * 1024 * 1024)

        tuned_payloads = []
        requested_ranges = []
        file_len = 10_000_000

        class _TuneAndResumeHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b"{}"
                if self.path == "/settings":
                    tuned_payloads.append(json.loads(body.decode("utf-8")))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"success":true}')
                    return
                resp = json.dumps({"files": [{"path": "Film.2026.1080p.mkv", "length": file_len}]}).encode("utf-8")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(resp)

            def do_GET(self):
                if self.path == "/heartbeat":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"success":true}')
                    return
                rng = self.headers.get("Range", "bytes=0-262143").replace("bytes=", "")
                s_str, e_str = rng.split("-", 1)
                start = int(s_str)
                end = min(file_len - 1, int(e_str) if e_str else file_len - 1)
                requested_ranges.append((start, end))
                chunk = b"M" * (end - start + 1)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_len}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TuneAndResumeHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base_url = f"http://127.0.0.1:{port}"
            self.assertTrue(sup.tune_engine_settings(base_url, disk_cache_bytes=2 * 1024**3))
            self.assertEqual(len(tuned_payloads), 1)
            self.assertGreaterEqual(tuned_payloads[0]["btDownloadSpeedSoftLimit"], 33554432)

            with install_kodi_stubs(
                reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.playback.embedded"),
                settings={"torrent_engine": "Integrado", "embedded_engine_url": base_url},
            ) as ctx:
                from resources.lib.mediacore.models import StreamRelease

                emb = ctx.embedded.EmbeddedEngineProvider(base_url=base_url, ensure_running_fn=lambda: True, sleep_fn=lambda _s: None)
                rel = StreamRelease(
                    title="Film MKV",
                    info_hash="e" * 40,
                    url=f"magnet:?xt=urn:btih:{'e' * 40}",
                    extra={"resume_ratio": 0.4},
                )
                res = emb.resolve(rel)
                self.assertTrue(res.success)
                expected_resume_off = int(file_len * 0.4)
                self.assertTrue(any(s == expected_resume_off for s, _e in requested_ranges), requested_ranges)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
