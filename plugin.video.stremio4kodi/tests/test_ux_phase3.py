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

            # submitted_text and is_saved MUST persist after server.stop() (used by prompt_text_via_qr)
            self.assertTrue(srv.is_saved)
            self.assertEqual(srv.submitted_text, "https://torrentio.strem.fun/manifest.json")

    def test_prompt_text_via_qr_returns_submitted_query_after_stop(self):
        from unittest.mock import patch

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.websetup.lan_input", "resources.lib.websetup.dialog"),
        ) as ctx:
            li_mod = ctx.lan_input
            orig_start = li_mod.LanInputServer.start

            def start_and_post(srv_self):
                url = orig_start(srv_self)

                def _client():
                    time.sleep(0.05)
                    req = Request(
                        f"http://127.0.0.1:{srv_self.port}/submit?k={srv_self.session_token}",
                        data=json.dumps({"text": "Interstellar"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(req, timeout=3) as resp:
                        resp.read()

                threading.Thread(target=_client, daemon=True).start()
                return url

            with patch.object(li_mod, "lan_ip", return_value="192.168.1.50"), \
                 patch.object(li_mod.LanInputServer, "start", start_and_post):
                got = li_mod.prompt_text_via_qr("Buscar QR", timeout=10)
            self.assertEqual(got, "Interstellar")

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
                "streams_v3_tt0133093_movie",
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
            r_fr = StreamRelease(source_name="Torrentio", title="Movie.2024.1080p.TRUEFRENCH.WEB-DL", info_hash="3" * 40, seeds=25)

            ranker = ctx.ranker.ScoringEngine()
            ranked = ranker.process_and_rank([r_pt, r_fr, r_en_high])
            # In Seeds mode: highest-seed P2P stream sits at top (EN 500), then equal-seed ties follow FR > PT
            self.assertEqual([r.info_hash for r in ranked], ["1" * 40, "3" * 40, "2" * 40])

            # Cached Debrid / direct HTTP streams always sit at top prioritized by FR > PT > EN
            r_pt_rd = StreamRelease(source_name="Torrentio", title="Movie.2024.1080p.PT-BR.DUBLADO", info_hash="4" * 40, seeds=5, is_debrid_cached=True, debrid_provider="RD")
            r_fr_rd = StreamRelease(source_name="Torrentio", title="Movie.2024.1080p.TRUEFRENCH.WEB-DL", info_hash="5" * 40, seeds=1, is_debrid_cached=True, debrid_provider="RD")
            r_direct_fr = StreamRelease(source_name="WebStreamr", title="Movie.2024.1080p.FRENCH", url="https://cdn.example.invalid/fr.mp4", seeds=0)
            ranked_rd = ranker.process_and_rank([r_en_high, r_pt_rd, r_fr_rd, r_direct_fr])
            self.assertEqual([r.url or r.info_hash for r in ranked_rd], ["5" * 40, "https://cdn.example.invalid/fr.mp4", "4" * 40, "1" * 40])

    def test_launch_stream_and_monitor_populate_osd_metadata_and_thumb(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router", "resources.lib.routes.common"),
            settings={"tmdb_enabled": "true", "resume_enabled": "false", "subs_auto_download": "false"},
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

    def test_tmdb_fetch_respects_single_timeout_budget(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.tmdb")) as ctx:
            client = ctx.tmdb.TMDBClient()
            called = []
            import urllib.request
            orig_urlopen = urllib.request.urlopen

            def _slow_urlopen(req, timeout=10):
                called.append("urllib")
                time.sleep(1.1)
                raise TimeoutError("timed out")

            try:
                urllib.request.urlopen = _slow_urlopen
                res = client._fetch_url("https://api.themoviedb.org/3/movie/1", timeout=2.0)
                self.assertIsNone(res)
                self.assertEqual(called, ["urllib"])
            finally:
                urllib.request.urlopen = orig_urlopen
                client.cache.close()

    def test_streams_resolves_tmdb_inside_cancellable_worker(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router"),
            progress_cancel_after=True,
        ) as ctx:
            r = ctx.router.Router()
            tmdb_called_in_worker = []

            def _slow_ext(mt, tid):
                tmdb_called_in_worker.append((mt, tid))
                time.sleep(0.2)
                return "tt0133093"

            r.tmdb.get_external_ids = _slow_ext
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "15", "?action=streams&imdb_id=tmdb:603&media_type=movie&title=Matrix"])
            self.assertTrue(any(ev[0] == "create" for ev in ctx.env.progress_events))
            self.assertFalse(ctx.env.end_directory_calls[-1][1])
            r.cache.close()

    def test_filter_stream_list_cycle_languages_and_vo_mode(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.routes.streams"),
            settings={"priority_lang_1": "es", "priority_lang_2": "fr", "spanish_filter_mode": "boost"},
        ) as ctx:
            cycle = ctx.streams.get_stream_filter_cycle()
            self.assertEqual(cycle, ["", "es", "fr", "vo"])

            streams_data = [
                {"title": "Film.2024.1080p.Castellano.x265"},
                {"title": "Film.2024.1080p.TRUEFRENCH.WEB-DL"},
                {"title": "Film.2024.1080p.ENGLISH.BluRay"},
            ]
            self.assertEqual(len(ctx.streams.filter_stream_list(streams_data, lang_filter="fr")), 1)
            vo = ctx.streams.filter_stream_list(streams_data, lang_filter="vo")
            # V.O. mode excludes Spanish-dubbed CAST/LAT releases while keeping FR/EN
            self.assertEqual(len(vo), 2)

    def test_dual_srt_merge_and_auto_attach_for_language_learning(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.subtitles",
                "resources.lib.routes.common",
                "resources.lib.router",
            ),
            settings={
                "subs_enabled": "true",
                "subs_auto_download": "true",
                "subs_dual_enabled": "true",
                "subs_learning_lang": "fr",
                "priority_lang_1": "es",
                "tmdb_enabled": "false",
                "resume_enabled": "false",
            },
        ) as ctx:
            es_srt = "1\n00:00:01,000 --> 00:00:03,000\nHola mundo\n\n2\n00:00:05,000 --> 00:00:07,000\nSolo nativo\n"
            fr_srt = "1\n00:00:01,100 --> 00:00:02,900\nBonjour tout le monde\n"
            merged = ctx.subtitles.merge_dual_srt(es_srt, fr_srt)
            self.assertIn('<font color="#B0BEC5">Hola mundo</font>\nBonjour tout le monde', merged)
            self.assertIn('<font color="#B0BEC5">Solo nativo</font>', merged)

            # Verify prepare_subtitles_for_playback builds Dual first and launch_stream attaches it
            ctx.subtitles.fetch_subtitles_rich = lambda *a, **k: [
                {"lang": "spa", "iso1": "es", "lang_name": "Espanol", "filename": "movie.es.srt", "url": "http://127.0.0.1/es.srt"},
                {"lang": "fre", "iso1": "fr", "lang_name": "Frances", "filename": "movie.fr.srt", "url": "http://127.0.0.1/fr.srt"},
            ]

            def _fake_dl(url, filename=None):
                p = os.path.join(ctx.subtitles._sub_temp_dir(), filename)
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(es_srt if "es.srt" in str(url) else fr_srt)
                return p

            ctx.subtitles.download_subtitle_file = _fake_dl

            r = ctx.router.Router()
            r.resolver.resolve = lambda s: "http://127.0.0.1:8090/stream/film.mkv"
            ctx.common.launch_stream(
                r,
                {"title": "Film.2024.1080p", "infoHash": "d" * 40},
                "tt0133093",
                "movie",
                "Film",
            )
            self.assertEqual(len(ctx.env.played_urls), 1)
            _url, li = ctx.env.played_urls[0]
            self.assertTrue(li.subtitles)
            self.assertIn("Dual [Gris ES - Abajo FR]", os.path.basename(li.subtitles[0]))
            self.assertTrue(os.path.exists(li.subtitles[0]))
            r.cache.close()

    def test_any_native_language_user_can_learn_other_language_in_dual_and_vo(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.rtn",
                "resources.lib.mediacore.scoring.ranker",
                "resources.lib.subtitles",
            ),
            settings={
                "priority_lang_1": "vo",
                "subs_language": "en",
                "subs_dual_enabled": "true",
                "subs_learning_lang": "es",
            },
        ) as ctx:
            from resources.lib.mediacore.models import StreamRelease

            self.assertEqual(ctx.config.Config.priority_languages(), ["vo"])
            r_dub = StreamRelease(source_name="Torrentio", title="Serie.S01E01.1080p.Castellano", info_hash="1" * 40, seeds=50)
            r_vo = StreamRelease(source_name="Torrentio", title="Serie.S01E01.1080p.WEB-DL.x265", info_hash="2" * 40, seeds=50)
            ranked = ctx.ranker.ScoringEngine().process_and_rank([r_dub, r_vo])
            # With equal healthy seeds and priority_lang_1='vo', non-dubbed stream comes first while keeping dubbed option below
            self.assertEqual([r.info_hash for r in ranked], ["2" * 40, "1" * 40])

            es_srt = "1\n00:00:01,000 --> 00:00:03,000\nBuenos dias\n"
            en_srt = "1\n00:00:01,000 --> 00:00:03,000\nGood morning\n"
            ctx.subtitles.fetch_subtitles_rich = lambda *a, **k: [
                {"lang": "spa", "iso1": "es", "lang_name": "Espanol", "filename": "s.es.srt", "url": "http://127.0.0.1/es.srt"},
                {"lang": "eng", "iso1": "en", "lang_name": "English", "filename": "s.en.srt", "url": "http://127.0.0.1/en.srt"},
            ]

            def _fake_dl(url, filename=None):
                p = os.path.join(ctx.subtitles._sub_temp_dir(), filename)
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(es_srt if "es.srt" in str(url) else en_srt)
                return p

            ctx.subtitles.download_subtitle_file = _fake_dl
            paths = ctx.subtitles.prepare_subtitles_for_playback("tt1234567", "movie")
            self.assertTrue(paths)
            self.assertIn("Dual [Gris EN - Abajo ES]", os.path.basename(paths[0]))
            with open(paths[0], "r", encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn('<font color="#B0BEC5">Good morning</font>\nBuenos dias', content)

    def test_torrserver_selects_matching_episode_from_season_pack_file_stats(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.playback.torrserver"),
        ) as ctx:
            from resources.lib.mediacore.models import StreamRelease
            import json
            import urllib.request

            prov = ctx.torrserver.TorrServerProvider(sleep_fn=lambda _s: None)
            prov.is_alive = lambda timeout=None: True

            class _Resp:
                headers = {}

                def __init__(self, payload):
                    self._raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def read(self, _n=-1): return self._raw if _n < 0 else self._raw[:_n]

            orig_urlopen = urllib.request.urlopen
            calls = []

            def _fake_urlopen(req, timeout=1.0):
                if "/stream/" in req.full_url:
                    calls.append((req.full_url, "stream"))
                    return _Resp(b"\x1a\x45\xdf\xa3" + (b"\x00" * 65532))
                body = json.loads(req.data.decode("utf-8")) if req.data else {}
                calls.append((req.full_url, body.get("action")))
                if req.full_url.endswith("/settings"):
                    return _Resp({"UseDisk": False})
                if body.get("action") == "get":
                    return _Resp({
                        "file_stats": [
                            {"id": 1, "path": "Modern Family/S01/Info.nfo", "length": 1024},
                            {"id": 2, "path": "Modern Family/S01/Modern.Family.S01E01.1080p.mkv", "length": 900000000},
                            {"id": 3, "path": "Modern Family/S02/Modern.Family.S02E05.1080p.mkv", "length": 1500000000},
                        ]
                    })
                return _Resp({})

            try:
                urllib.request.urlopen = _fake_urlopen
                rel = StreamRelease(
                    title="Modern Family [S01-S11]",
                    info_hash="e" * 40,
                    file_idx=None,
                    extra={"season": "1", "episode": "1"},
                )
                res = prov.resolve(rel)
                self.assertTrue(res.success)
                self.assertIn("index=2&play", res.url)
                self.assertEqual(res.title, "Modern.Family.S01E01.1080p.mkv")
            finally:
                urllib.request.urlopen = orig_urlopen

    def test_rotten_tomatoes_caches_scores_and_negative_misses_without_typeerror(self):
        import urllib.request

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.rottentomatoes"),
            settings={"rt_enabled": "true", "cache_enabled": "true"},
        ) as ctx:
            orig_urlopen = urllib.request.urlopen
            calls = []

            class _FakeResp:
                def __init__(self, body):
                    self._raw = json.dumps(body).encode("utf-8")
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def read(self, _n=-1): return self._raw

            def _fake_urlopen(req, timeout=1.0):
                url_str = req.full_url if hasattr(req, "full_url") else str(req)
                if "omdbapi.com" not in url_str:
                    return orig_urlopen(req, timeout=timeout)
                calls.append(url_str)
                self.assertTrue(url_str.startswith("https://www.omdbapi.com/"))
                if "tt0133093" in req.full_url:
                    return _FakeResp({
                        "Response": "True",
                        "Ratings": [{"Source": "Rotten Tomatoes", "Value": "83%"}],
                        "Metascore": "73",
                        "Plot": "Neo discovers the Matrix.",
                        "Awards": "Won 4 Oscars.",
                    })
                return _FakeResp({"Response": "False", "Error": "Movie not found!"})

            try:
                urllib.request.urlopen = _fake_urlopen
                rt = ctx.rottentomatoes.RottenTomatoesClient()
                items = [
                    {"name": "The Matrix", "imdb_id": "tt0133093", "year": "1999"},
                    {"name": "Unknown Indie", "imdb_id": "tt9999999", "year": "2025"},
                ]
                rt.enrich_items(items)
                self.assertEqual(items[0].get("rt_score"), "83")
                self.assertEqual(len(calls), 2)

                # Second call must hit SQLite cache for BOTH positive and negative items (0 new HTTP calls)
                calls.clear()
                rt.enrich_items(items)
                self.assertEqual(calls, [])
                rt.cache.close()
            finally:
                urllib.request.urlopen = orig_urlopen

    def test_favorites_renders_instantly_and_continue_watching_one_click_resume(self):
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
                "resources.lib.routes.home",
            ),
            settings={
                "tmdb_enabled": "true",
                "resume_enabled": "true",
                "subs_auto_download": "false",
                "torrent_engine": "Integrado",
            },
        ) as ctx:
            r = ctx.router.Router()
            r.tmdb.find_by_imdb_id = lambda *_a: (_ for _ in ()).throw(AssertionError("favorites() must not call TMDB network"))
            r.cache.add_favorite("tt0133093", "movie", "The Matrix", "1999", "https://img/m.jpg")
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "20", "?action=favorites"])
            self.assertEqual(len(ctx.env.directory_items), 1)

            # Save resume position + last stream via launch_stream, then verify 1-click resume_play
            r.cache.save_resume("tt0133093", "movie", "The Matrix", "https://img/m.jpg", "tt0133093", 0, 0, 1200.0, 7200.0)
            r.cache.set("resume_stream:tt0133093", {"title": "Matrix 1080p", "infoHash": "f" * 40}, ttl=3600)
            r.resolver.resolve = lambda stream, on_progress=None, cancel_event=None: "http://127.0.0.1:11470/" + ("f" * 40) + "/0"

            ctx.env.directory_items.clear()
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "21", "?action=continue_watching"])
            self.assertEqual(len(ctx.env.directory_items), 1)
            _h, cw_url, cw_li, _is_f = ctx.env.directory_items[0]
            self.assertIn("action=resume_play", cw_url)
            ctx_labels = [c[0] for c in cw_li.context_menu]
            self.assertIn("Quitar de Seguir viendo", ctx_labels)
            self.assertIn("Elegir otra fuente (Streams)", ctx_labels)

            # Clicking resume_play launches stream directly at 1200s without opening select dialog
            ctx.env.select_dialogs.clear()
            ctx.env.played_urls.clear()
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "22", "?action=resume_play&imdb_id=tt0133093&media_type=movie&title=The%20Matrix"])
            self.assertEqual(ctx.env.select_dialogs, [])
            self.assertEqual(len(ctx.env.played_urls), 1)
            self.assertEqual(r.cache.get("_chosen_resume_pos"), 1200.0)

            # remove_continue_watching removes both resume row and saved stream
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "23", "?action=remove_continue_watching&content_id=tt0133093&title=The%20Matrix"])
            self.assertIsNone(r.cache.get_resume("tt0133093"))
            self.assertIsNone(r.cache.get("resume_stream:tt0133093"))
            r.cache.close()

    def test_stream_selector_preselects_first_stream_and_advances_after_dead_link(self):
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
                "resources.lib.routes.streams",
            ),
            settings={
                "reopen_streams_on_cancel": "true",
                "resume_enabled": "false",
                "subs_auto_download": "false",
                "tmdb_enabled": "false",
            },
            # Pick index 1 (Stream #1, which stalls) -> then cancel (-1) on reopen
            select_choices=[1, -1],
        ) as ctx:
            r = ctx.router.Router()
            r.cache.set(
                "streams_v3_tt0133093_movie",
                [
                    {"title": "Dead.1080p", "name": "Torrentio", "infoHash": "1" * 40},
                    {"title": "Healthy.1080p", "name": "Torrentio", "infoHash": "2" * 40},
                ],
                ttl=3600,
            )

            def _stalled_resolve(s, on_progress=None, cancel_event=None):
                r.resolver.last_result = PlaybackResult(success=False, provider="Integrado", error="0 B/s", stalled=True)
                return None

            r.resolver.resolve = _stalled_resolve
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "24", "?action=streams&imdb_id=tt0133093&media_type=movie&title=Matrix"])
            # First dialog preselected index 1 (Stream #1); after Stream #1 stalled, second dialog preselected index 2 (Stream #2)
            self.assertEqual(ctx.env.select_preselects[:2], [1, 2])
            self.assertIn("[SIN RESPUESTA]", ctx.env.select_dialogs[1][1][1])
            r.cache.close()

    def test_kodi_stream_cache_tuning_and_premature_eof_recovery(self):
        import importlib
        import xml.etree.ElementTree as ET

        # 1. Kodi 20 (e.g. CoreELEC 20.5): upgrades <buffermode>0</buffermode> -> 1,
        # clamps aggressive <readfactor>20</readfactor> -> 4, preserves user memorysize,
        # and ensures >=60s curl timeouts.
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.dependencies",
                "resources.lib.ui",
                "resources.lib.router",
                "resources.lib.routes.streams",
            ),
            kodi_version="20.5 (20.5.0)",
            settings={"elementum_auto_config": "true", "reopen_streams_on_cancel": "true"},
            select_choices=[-1],
        ) as ctx:
            adv_path = os.path.join(ctx.env.profile_dir, "advancedsettings.xml")
            with open(adv_path, "w", encoding="utf-8") as fh:
                fh.write(
                    '<advancedsettings version="1.0"><cache><buffermode>0</buffermode>'
                    '<memorysize>62914560</memorysize><readfactor>20</readfactor></cache></advancedsettings>'
                )
            self.assertTrue(ctx.dependencies.ensure_kodi_stream_cache())
            root = ET.parse(adv_path).getroot()
            self.assertEqual(root.findtext("cache/buffermode"), "1")
            self.assertEqual(root.findtext("cache/memorysize"), "62914560")
            self.assertEqual(root.findtext("cache/readfactor"), "4")
            self.assertEqual(root.findtext("network/curlclienttimeout"), "60")
            self.assertEqual(root.findtext("network/curllowspeedtime"), "60")
            # Second pass is idempotent
            self.assertFalse(ctx.dependencies.ensure_kodi_stream_cache())

            # 2. Premature EOF at 5% marks dropped hash, notifies user, and reopens streams on next healthy link
            srv_mod = importlib.import_module("service")
            importlib.reload(srv_mod)

            r = ctx.router.Router()
            r.cache.set(
                "_playback_context",
                {
                    "content_id": "tt9213874",
                    "media_type": "movie",
                    "title": "Breeder",
                    "info_hash": "8" * 40,
                },
                ttl=3600,
            )
            mon = srv_mod.PlaybackMonitor(r.cache)
            mon._last_pos = 300.0
            mon._last_dur = 6000.0
            mon.onPlayBackEnded()
            time.sleep(0.05)

            self.assertEqual(r.cache.get("_dropped_stream_hash"), "8" * 40)
            self.assertTrue(any("5%" in str(n) for n in ctx.env.notifications), ctx.env.notifications)
            self.assertTrue(any("skip_resume_prompt=true" in cmd for cmd in ctx.env.builtins), ctx.env.builtins)

            # Opening streams automatically flags "8"*40 and preselects Stream #2 (index 2)
            r.cache.set(
                "streams_v3_tt9213874_movie",
                [
                    {"title": "Unstable.1080p", "name": "Torrentio", "infoHash": "8" * 40},
                    {"title": "Stable.1080p", "name": "Torrentio", "infoHash": "9" * 40},
                ],
                ttl=3600,
            )
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "35", "?action=streams&imdb_id=tt9213874&media_type=movie&title=Breeder&skip_resume_prompt=true"])
            self.assertEqual(ctx.env.select_preselects[-1], 2)
            self.assertIn("[SIN RESPUESTA]", ctx.env.select_dialogs[-1][1][1])
            r.cache.close()

    def test_acestream_auto_engine_fallback_horus_id_and_aceweb_json_flow(self):
        import http.server
        import json as _json
        import socketserver
        import threading

        state = {"stopped": 0, "ticks": 0}

        class _MockAceHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/webui/api/service"):
                    body = _json.dumps({"result": {"version": "3.2.17"}, "error": None}).encode()
                elif self.path.startswith("/ace/getstream"):
                    port = self.server.server_address[1]
                    body = _json.dumps({
                        "response": {
                            "playback_url": f"http://127.0.0.1:{port}/ace/r/demo/stream",
                            "stat_url": f"http://127.0.0.1:{port}/ace/stat/demo/stream",
                            "command_url": f"http://127.0.0.1:{port}/ace/cmd/demo/stream",
                        },
                        "error": None,
                    }).encode()
                elif self.path.startswith("/ace/stat/"):
                    state["ticks"] += 1
                    body = _json.dumps({"response": {"status": "dl", "progress": 100, "peers": 5, "speed_down": 600}}).encode()
                elif self.path.startswith("/ace/cmd/"):
                    state["stopped"] += 1
                    body = b'{"response":"ok","error":null}'
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        httpd = socketserver.TCPServer(("127.0.0.1", 0), _MockAceHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        try:
            # 1. Legacy Plexus setting without Plexus installed auto-switches to live AceWeb
            with install_kodi_stubs(
                reload=(
                    "resources.lib.compat",
                    "resources.lib.config",
                    "resources.lib.cache",
                    "resources.lib.acestream",
                    "resources.lib.ui",
                    "resources.lib.router",
                    "resources.lib.routes.acestream",
                ),
                settings={
                    "acestream_engine": "Plexus",
                    "acestream_host": "127.0.0.1",
                    "acestream_port": str(port),
                },
            ) as ctx:
                import resources.lib.acestream as ace_mod
                import resources.lib.routes.acestream as ace_route

                self.assertEqual(ace_mod.AceStreamClient.resolve_effective_engine("Plexus"), "AceWeb")
                self.assertEqual(ace_mod.AceStreamClient.resolve_effective_engine("Auto"), "AceWeb")
                self.assertEqual(
                    ace_route._rewrite_aceweb_host("http://127.0.0.1:6878/ace/r/abc", "192.168.1.50"),
                    "http://192.168.1.50:6878/ace/r/abc",
                )

                # Horus URL must use id= (not infohash=)
                horus_url = ace_mod.AceStreamClient.build_play_url("a" * 40, "M+ LaLiga", engine="Horus")
                self.assertIn("action=play&id=" + ("a" * 40), horus_url)
                self.assertNotIn("infohash=", horus_url)

                r = ctx.router.Router()
                r.dispatch([
                    "plugin://plugin.video.stremio4kodi/",
                    "42",
                    f"?action=acestream_play&ace_hash={'a' * 40}&title=M%2B+LaLiga",
                ])
                self.assertTrue(any(ok and "/ace/r/demo/stream" in str(getattr(li, "path", "")) for _h, ok, li in ctx.env.resolved_urls))
                self.assertTrue(r.cache.get("acestream:last_command_url"))
                r.cache.close()

            # 2. Horus delegation resolves handle cleanly (False) before PlayMedia to avoid unplayable error
            with install_kodi_stubs(
                reload=(
                    "resources.lib.compat",
                    "resources.lib.config",
                    "resources.lib.cache",
                    "resources.lib.acestream",
                    "resources.lib.ui",
                    "resources.lib.router",
                    "resources.lib.routes.acestream",
                ),
                settings={"acestream_engine": "Horus"},
                cond_visibility={"System.AddonIsEnabled(script.module.horus)": True},
            ) as ctx:
                r = ctx.router.Router()
                r.dispatch([
                    "plugin://plugin.video.stremio4kodi/",
                    "43",
                    f"?action=acestream_play&ace_hash={'b' * 40}&title=DAZN+1",
                ])
                self.assertTrue(any(h == 43 and ok is False for h, ok, _li in ctx.env.resolved_urls))
                self.assertTrue(any("plugin://script.module.horus/?action=play&id=" + ("b" * 40) in cmd for cmd in ctx.env.builtins))
                r.cache.close()
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
