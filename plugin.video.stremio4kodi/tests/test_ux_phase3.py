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

    def test_run_cancellable_progress_is_strictly_monotonic(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.ui_async")) as ctx:
            rep = ctx.ui_async.ProgressReporter(5, "Inicio")

            def _work():
                time.sleep(0.12)
                rep.set(45, "Mitad")
                time.sleep(0.12)
                rep.set(20, "Nunca debe bajar")
                time.sleep(0.12)
                rep.set(85, "Casi listo")
                time.sleep(0.12)
                return "done"

            res = ctx.ui_async.run_cancellable(
                _work,
                heading="Buscando fuentes",
                message="Consultando",
                poll_interval=0.05,
                reporter=rep,
            )
            self.assertEqual(res, "done")
            updates = [ev[1] for ev in ctx.env.progress_events if ev[0] == "update"]
            self.assertTrue(len(updates) >= 3)
            self.assertEqual(updates[-1], 100)
            for a, b in zip(updates, updates[1:]):
                self.assertLessEqual(a, b, f"Progress went backwards: {updates}")

    def test_stremio_get_respects_total_timeout_budget(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.stremio")) as ctx:
            client = ctx.stremio.StremioClient()
            called = []

            def _slow_urllib(url, timeout):
                called.append("urllib")
                time.sleep(0.9)
                return None

            client._get_urllib = _slow_urllib
            client._get_requests = lambda u, t: (called.append("requests"), None)[1]
            client._get_curl = lambda u, t: (called.append("curl"), None)[1]

            res = client._get("https://example.invalid/stream/movie/tt1.json", timeout=1.0)
            self.assertIsNone(res)
            self.assertEqual(called, ["urllib"])
            client.cache.close()

    def test_sources_manager_skips_live_acestream_for_vod_and_reports_progress(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.sources.live", "resources.lib.mediacore.sources.manager"),
            settings={"acestream_enabled": "true"},
        ) as ctx:
            from resources.lib.mediacore.models import MediaItem, StreamRelease

            mgr = ctx.manager.SourcesManager()
            live_called = []
            mgr.live.search = lambda item: (live_called.append(item), [])[1]
            mgr.stremio.search = lambda item: [StreamRelease(source_name="Torrentio", title="Movie 1080p", info_hash="a" * 40)]
            mgr.dht.search = lambda item: []

            progress_ticks = []
            releases = mgr.search_all(
                MediaItem(media_type="movie", title="Dune", ids={"imdb": "tt1160419"}),
                on_progress=lambda pct, msg: progress_ticks.append((pct, msg)),
            )
            self.assertEqual(live_called, [])
            self.assertEqual(len(releases), 1)
            self.assertEqual(len(progress_ticks), 2)

    def test_streams_route_closes_directory_with_succeeded_false(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router"),
            select_choice=-1,
        ) as ctx:
            r = ctx.router.Router()
            r.cache.set(
                "streams_v2_tt0133093_movie",
                [{"title": "Matrix.1999.1080p.Castellano", "name": "Torrentio", "infoHash": "b" * 40}],
                ttl=3600,
            )
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "12", "?action=streams&imdb_id=tt0133093&media_type=movie&title=Matrix"])
            self.assertTrue(ctx.env.end_directory_calls)
            _handle, succeeded, _upd, _c2d = ctx.env.end_directory_calls[-1]
            self.assertFalse(succeeded)
            r.cache.close()

    def test_playback_monitor_skips_reopen_after_natural_completion(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache"),
            settings={"reopen_streams_on_cancel": "true", "auto_next_episode": "false"},
        ) as ctx:
            import importlib
            srv_mod = importlib.import_module("service")
            importlib.reload(srv_mod)

            db = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "srv.db"))
            db.set("_playback_context", {"content_id": "tt0133093", "media_type": "movie", "title": "Matrix"}, ttl=3600)
            mon = srv_mod.PlaybackMonitor(db)
            mon._last_pos = 100.0
            mon._last_dur = 100.0
            mon.onPlayBackEnded()
            mon._last_reopen_time = 0.0
            mon._reopen_streams()

            self.assertFalse(any("Container.Update" in cmd for cmd in ctx.env.builtins))
            db.close()

    def test_rtn_and_ranker_multi_language_priority_without_hiding_others(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.rtn",
                "resources.lib.mediacore.scoring.ranker",
            ),
            settings={
                "priority_lang_1": "fr",
                "priority_lang_2": "pt",
                "priority_lang_3": "zh",
                "spanish_filter_mode": "boost",
                "torrent_sort": "Seeds",
            },
        ) as ctx:
            from resources.lib.mediacore.models import StreamRelease

            samples = {
                "en": ctx.rtn.RTN.parse({"title": "Movie.2024.1080p.ENGLISH.WEB-DL"}),
                "fr": ctx.rtn.RTN.parse({"title": "Movie.2024.1080p.TRUEFRENCH.WEB-DL"}),
                "pt": ctx.rtn.RTN.parse({"title": "Movie.2024.1080p.PT-BR.DUBLADO"}),
                "de": ctx.rtn.RTN.parse({"title": "Movie.2024.1080p.GERMAN.WEB-DL"}),
                "it": ctx.rtn.RTN.parse({"title": "Movie.2024.1080p.ITALIANO.WEB-DL"}),
                "hi": ctx.rtn.RTN.parse({"title": "Movie.2024.1080p.HINDI.WEB-DL"}),
                "zh": ctx.rtn.RTN.parse({"title": "Movie.2024.1080p.MANDARIN.WEB-DL"}),
            }
            for iso, meta in samples.items():
                self.assertIn(iso, meta["detected_langs"], f"{iso} not detected in {meta}")
                lbl = ctx.rtn.RTN.format_label({"title": f"Movie.2024.1080p.{iso.upper()}"})
                self.assertIsInstance(lbl, str)

            r_en_high = StreamRelease(source_name="Torrentio", title="Movie.2024.1080p.ENGLISH.WEB-DL", info_hash="1" * 40, seeds=500)
            r_pt = StreamRelease(source_name="Torrentio", title="Movie.2024.1080p.PT-BR.DUBLADO", info_hash="2" * 40, seeds=25)
            r_fr = StreamRelease(source_name="Torrentio", title="Movie.2024.1080p.TRUEFRENCH.WEB-DL", info_hash="3" * 40, seeds=15)

            ranker = ctx.ranker.ScoringEngine()
            ranked = ranker.process_and_rank([r_en_high, r_pt, r_fr])
            # All 3 streams remain visible; priority order FR > PT > EN despite higher seeds on EN
            self.assertEqual([r.info_hash for r in ranked], ["3" * 40, "2" * 40, "1" * 40])

    def test_launch_stream_and_monitor_populate_osd_metadata_and_thumb(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router", "resources.lib.routes.common"),
            settings={"tmdb_enabled": "true", "resume_enabled": "false"},
        ) as ctx:
            import importlib

            r = ctx.router.Router()
            r.base_url = "plugin://plugin.video.stremio4kodi/"
            r.params = {"tmdb_id": "693134", "imdb_id": "tt15239678", "media_type": "movie", "title": "Dune 2"}
            r.resolver.resolve = lambda s: "http://127.0.0.1:8090/stream/dune.mkv"
            r.tmdb.get_details = lambda mt, tid: (
                {
                    "title": "Dune: Parte Dos",
                    "original_title": "Dune: Part Two",
                    "year": "2024",
                    "description": "Paul Atreides se une a los Fremen.",
                    "poster": "https://img.test/poster.jpg",
                    "fanart": "https://img.test/fanart.jpg",
                    "imdbRating": "8.4",
                    "genres": ["Ciencia ficcion", "Aventura"],
                    "duration": 9960,
                },
                {},
            )

            ctx.common.launch_stream(
                r,
                {"title": "Dune.2024.1080p.Castellano", "infoHash": "c" * 40},
                "tt15239678",
                "movie",
                "Dune: Parte Dos",
            )
            self.assertEqual(len(ctx.env.played_urls), 1)
            _url, li = ctx.env.played_urls[0]
            self.assertEqual(li.art.get("thumb"), "https://img.test/poster.jpg")
            self.assertEqual(li.art.get("poster"), "https://img.test/poster.jpg")
            self.assertEqual(li.art.get("fanart"), "https://img.test/fanart.jpg")
            self.assertEqual(li._info_tag.data.get("plot"), "Paul Atreides se une a los Fremen.")
            self.assertEqual(li._info_tag.data.get("year"), 2024)
            self.assertEqual(li._info_tag.data.get("duration"), 9960)
            self.assertIn("Ciencia ficcion", li._info_tag.data.get("genre", []))

            # PlaybackMonitor._apply_player_metadata re-applies tag on active video
            ctx.env.playing_video = True
            srv_mod = importlib.import_module("service")
            importlib.reload(srv_mod)
            mon = srv_mod.PlaybackMonitor(r.cache)
            mon.onPlayBackStarted()
            self.assertTrue(ctx.env.updated_info_tags)
            upd = ctx.env.updated_info_tags[-1]
            self.assertEqual(upd.art.get("thumb"), "https://img.test/poster.jpg")
            self.assertEqual(upd._info_tag.data.get("plot"), "Paul Atreides se une a los Fremen.")
            r.cache.close()


if __name__ == "__main__":
    unittest.main()
