# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class TestPhase3UX(unittest.TestCase):
    def test_search_history_dedup_limit_and_clear(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache")) as ctx:
            db = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "hist.db"))
            try:
                for i in range(20):
                    db.add_search_history(f"Query {i}", limit=15)
                    time.sleep(0.002)
                hist = db.get_search_history(limit=15)
                self.assertEqual(len(hist), 15)
                self.assertEqual(hist[0], "Query 19")
                self.assertNotIn("Query 0", hist)

                # Case-insensitive dedup brings entry to front
                db.add_search_history("query 10", limit=15)
                hist2 = db.get_search_history(limit=15)
                self.assertEqual(len(hist2), 15)
                self.assertEqual(hist2[0], "query 10")
                self.assertNotIn("Query 10", hist2)

                db.clear_search_history()
                self.assertEqual(db.get_search_history(), [])
            finally:
                db.close()

    def test_ui_async_run_cancellable_success_error_and_cancel(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.ui_async")) as ctx:
            res = ctx.ui_async.run_cancellable(lambda: 42, heading="Test", message="Working")
            self.assertEqual(res, 42)
            self.assertEqual(ctx.env.progress_events[0][0], "create")
            self.assertEqual(ctx.env.progress_events[-1][0], "close")

            with self.assertRaises(RuntimeError):
                ctx.ui_async.run_cancellable(lambda: (_ for _ in ()).throw(RuntimeError("boom")), heading="Err")

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.ui_async"),
            progress_cancel_after=True,
        ) as ctx:
            gate = threading.Event()
            res = ctx.ui_async.run_cancellable(lambda: gate.wait(timeout=1.5), heading="Wait", poll_interval=0.01)
            self.assertIs(res, ctx.ui_async.CANCELLED)
            gate.set()

    def test_confirm_next_episode_countdown_complete_and_cancel(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.ui_async")) as ctx:
            ok = ctx.ui_async.confirm_next_episode_countdown("S01E02 - Test", seconds=1, step=0.05)
            self.assertTrue(ok)
            self.assertEqual(ctx.env.progress_events[-1][0], "close")

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.ui_async"),
            progress_cancel_after=2,
        ) as ctx:
            ok = ctx.ui_async.confirm_next_episode_countdown("S01E03", seconds=5, step=0.05)
            self.assertFalse(ok)
            self.assertEqual(ctx.env.progress_events[-1][0], "close")

    def test_addon_manager_crud_toggle_reorder_and_config_filtering(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.addon_manager"),
        ) as ctx:
            am = ctx.addon_manager
            cfg = ctx.config.Config
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "am.db"))
            cache.set("manifest_test", {"id": "abc"}, ttl=3600)

            ok, added = am.add_addon_url("https://custom.example.org/manifest.json", cache=cache)
            self.assertTrue(ok)
            self.assertEqual(added, "https://custom.example.org")
            self.assertIn("https://custom.example.org", cfg.stremio_addon_urls())
            # Manifest cache invalidated on modification
            self.assertIsNone(cache.get("manifest_test"))

            # Invalid scheme rejected
            bad_ok, _ = am.add_addon_url("ftp://bad.example.org", cache=cache)
            self.assertFalse(bad_ok)

            # Toggle disable hides URL from stremio_addon_urls() while keeping in stremio_addon_urls_all()
            enabled_after = am.toggle_addon_enabled("https://custom.example.org", cache=cache)
            self.assertFalse(enabled_after)
            self.assertNotIn("https://custom.example.org", cfg.stremio_addon_urls())
            self.assertIn("https://custom.example.org", cfg.stremio_addon_urls_all())

            # Re-enable and move up
            self.assertTrue(am.toggle_addon_enabled("https://custom.example.org", cache=cache))
            before_idx = cfg.stremio_addon_urls().index("https://custom.example.org")
            self.assertTrue(am.move_addon("https://custom.example.org", -1, cache=cache))
            after_idx = cfg.stremio_addon_urls().index("https://custom.example.org")
            self.assertEqual(after_idx, before_idx - 1)

            # Remove
            self.assertTrue(am.remove_addon_url("https://custom.example.org", cache=cache))
            self.assertNotIn("https://custom.example.org", cfg.stremio_addon_urls_all())
            cache.close()

    def test_elementum_auto_config_respects_user_opt_out(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.dependencies"),
            settings={"elementum_auto_config": "false"},
        ) as ctx:
            elem_dir = os.path.join(ctx.env.profile_dir, "..")
            self.assertFalse(ctx.config.Config.elementum_auto_config())
            # Should exit immediately without writing Elementum settings.xml anywhere
            ctx.dependencies.ensure_elementum_config()
            self.assertTrue(os.path.exists(ctx.env.profile_dir))
            self.assertEqual(os.listdir(ctx.env.profile_dir), [])
            _ = elem_dir

    def test_filter_stream_list_spanish_and_debrid_toggles(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.routes.streams")) as ctx:
            streams_data = [
                {"title": "Movie.2024.1080p.Castellano.x265", "_debrid_cached": True},
                {"title": "Movie.2024.1080p.WEB-DL.x264", "_debrid_cached": True},
                {"title": "Movie.2024.720p.Latino.WEB-DL", "_debrid_cached": False},
            ]
            f_es = ctx.streams.filter_stream_list(streams_data, only_spanish=True)
            self.assertEqual(len(f_es), 2)
            f_db = ctx.streams.filter_stream_list(streams_data, only_debrid=True)
            self.assertEqual(len(f_db), 2)
            f_both = ctx.streams.filter_stream_list(streams_data, only_spanish=True, only_debrid=True)
            self.assertEqual(len(f_both), 1)
            self.assertIn("Castellano", f_both[0]["title"])

    def test_lan_input_server_auth_and_submit(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.websetup.lan_input")) as ctx:
            srv = ctx.lan_input.LanInputServer(title="Test Input", prompt_label="Enter URL")
            url = srv.start()
            try:
                local_url = f"http://127.0.0.1:{srv.port}/?k={srv.session_token}"
                with urlopen(local_url, timeout=3) as resp:
                    html = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn("Enviar a Kodi", html)

                # Bad token rejected
                bad_req = Request(
                    f"http://127.0.0.1:{srv.port}/submit?k=wrong",
                    data=b'{"text":"abc"}',
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as err_ctx:
                    urlopen(bad_req, timeout=3)
                self.assertEqual(err_ctx.exception.code, 403)

                # Valid POST stores text cleanly
                good_req = Request(
                    f"http://127.0.0.1:{srv.port}/submit?k={srv.session_token}",
                    data=json.dumps({"text": "https://torrentio.strem.fun/manifest.json"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(good_req, timeout=3) as post_resp:
                    self.assertEqual(post_resp.status, 200)
                self.assertTrue(srv.is_saved)
                self.assertEqual(srv.submitted_text, "https://torrentio.strem.fun/manifest.json")
                _ = url
            finally:
                srv.stop()

    def test_search_with_existing_history_selects_recent_query(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router"),
            select_choices=[2, 1],
        ) as ctx:
            r = ctx.router.Router()
            r.cache.add_search_history("Matrix")
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "9", "?action=search"])
            self.assertTrue(any("action=search_results" in cmd and "Matrix" in cmd for cmd in ctx.env.builtins))
            r.cache.close()


if __name__ == "__main__":
    unittest.main()
