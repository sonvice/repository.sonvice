# -*- coding: utf-8 -*-
import base64
import os
import sys
import tempfile
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class TestMediaCore(unittest.TestCase):
    def test_mediacore_has_zero_xbmc_imports(self):
        mc_dir = os.path.join(ADDON_ROOT, "resources", "lib", "mediacore")
        for root_dir, _dirs, files in os.walk(mc_dir):
            for fname in files:
                if not fname.endswith(".py"):
                    continue
                path = os.path.join(root_dir, fname)
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
                for line in src.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("#"):
                        continue
                    self.assertNotRegex(
                        stripped,
                        r"^(import|from)\s+xbmc",
                        f"Forbidden xbmc* import found in {path}: {stripped}",
                    )

    def test_stream_release_hash_and_magnet_sanitization(self):
        from resources.lib.mediacore.models import StreamRelease

        raw_hex = "A" * 40
        b32 = base64.b32encode(bytes.fromhex(raw_hex)).decode("ascii")
        rel_b32 = StreamRelease(title="Test", info_hash=b32)
        self.assertEqual(rel_b32.info_hash, raw_hex.lower())

        dirty_mag = f"magnet:?xt=urn:btih:{raw_hex}&dn=My\r\nMovie\t2025\nextra=junk"
        rel_mag = StreamRelease(title="My Movie", url=dirty_mag)
        self.assertNotIn("\r", rel_mag.url)
        self.assertNotIn("\n", rel_mag.url)
        self.assertNotIn("\t", rel_mag.url)
        self.assertIn("tr=", rel_mag.url)

    def test_scoring_deduplicates_and_prioritizes_spanish_and_debrid(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.scoring.ranker"),
            settings={
                "torrent_sort": "Quality",
                "torrent_quality": "1080p",
                "spanish_boost": "true",
                "spanish_filter_mode": "boost",
                "spanish_variant": "castellano",
            },
        ) as ctx:
            from resources.lib.mediacore.models import StreamRelease

            ranker = ctx.ranker.ScoringEngine()
            h_shared = "1" * 40
            r_eng = StreamRelease(
                source_name="Torrentio",
                title="Movie.2024.1080p.WEB-DL.x264-GRP",
                info_hash="2" * 40,
                seeds=200,
                quality="1080p",
            )
            r_es_1 = StreamRelease(
                source_name="Torrentio",
                title="Pelicula.2024.1080p.Castellano.x265",
                info_hash=h_shared,
                seeds=20,
                quality="1080p",
                variant="Castellano",
            )
            r_es_2 = StreamRelease(
                source_name="Torznab",
                title="Pelicula.2024.1080p.Castellano.x265",
                info_hash=h_shared,
                seeds=80,
                quality="1080p",
                variant="Castellano",
                is_debrid_cached=True,
                debrid_provider="RD",
            )

            ranked = ranker.process_and_rank([r_eng, r_es_1, r_es_2])
            self.assertEqual(len(ranked), 2)
            top = ranked[0]
            self.assertEqual(top.info_hash, h_shared)
            self.assertEqual(top.seeds, 80)
            self.assertTrue(top.is_debrid_cached)
            self.assertIn("Torrentio", top.source_name)
            self.assertIn("Torznab", top.source_name)

    def test_playback_manager_strict_debrid_and_torrserver_fallback(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.mediacore.playback.manager"),
            settings={"strict_debrid": "true", "torrent_engine": "TorrServer"},
        ) as ctx:
            from resources.lib.mediacore.models import PlaybackResult, StreamRelease

            db_path = os.path.join(ctx.env.profile_dir, "test_pm.db")
            cache = ctx.cache.CacheDB(db_path=db_path)
            pm = ctx.manager.PlaybackManager(cache=cache)
            rel = StreamRelease(title="Movie", info_hash="3" * 40)

            res = pm.resolve(rel)
            self.assertFalse(res.success)
            self.assertTrue(res.blocked_by_policy)
            cache.close()

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.mediacore.playback.manager"),
            settings={"strict_debrid": "false", "torrent_engine": "TorrServer"},
            cond_visibility={"System.AddonIsEnabled(plugin.video.elementum)": True},
        ) as ctx:
            from resources.lib.mediacore.models import PlaybackResult, StreamRelease

            db_path = os.path.join(ctx.env.profile_dir, "test_pm2.db")
            cache = ctx.cache.CacheDB(db_path=db_path)
            pm = ctx.manager.PlaybackManager(cache=cache)

            # Step 1 of cascade: TorrServer offline -> boots Motor Integrado on-demand before touching Elementum
            pm.torrserver.resolve = lambda _r: PlaybackResult(success=False, provider="TorrServer", error="offline")
            pm.embedded.resolve = lambda r: PlaybackResult(
                success=True,
                url="http://127.0.0.1:11470/" + ("4" * 40) + "/0",
                provider="Integrado",
                title=r.title,
            )
            pm.elementum.resolve = lambda _r: (_ for _ in ()).throw(AssertionError("Should not reach Elementum when Integrado succeeds"))

            notices = []
            rel = StreamRelease(title="Movie", info_hash="4" * 40)
            res_emb = pm.resolve(rel, confirm_p2p=lambda: True, notify_fn=notices.append)
            self.assertTrue(res_emb.success)
            self.assertEqual(res_emb.provider, "Integrado")
            self.assertIn("Integrado", res_emb.fallback_notice)

            # Step 2 of cascade: TorrServer offline AND Integrado unavailable -> falls back to Elementum
            notices.clear()
            pm.embedded.resolve = lambda _r: PlaybackResult(success=False, provider="Integrado", error="unsupported")
            pm.elementum.resolve = lambda r: PlaybackResult(
                success=True,
                url="http://127.0.0.1:65220/files/test.mkv",
                provider="Elementum",
                title=r.title,
            )
            res = pm.resolve(rel, confirm_p2p=lambda: True, notify_fn=notices.append)
            self.assertTrue(res.success)
            self.assertEqual(res.provider, "Elementum")
            self.assertIn("Elementum", res.fallback_notice)
            self.assertEqual(len(notices), 2)

            # Dead swarm (stalled=True) stops cleanly without cascading across engines
            pm.embedded.resolve = lambda _r: PlaybackResult(success=False, provider="Integrado", error="0 B/s", stalled=True)
            pm.elementum.resolve = lambda _r: (_ for _ in ()).throw(AssertionError("Dead swarm must not cascade to Elementum"))
            res_dead = pm.resolve(rel, confirm_p2p=lambda: True)
            self.assertFalse(res_dead.success)
            self.assertTrue(res_dead.stalled)
            cache.close()

    def test_torznab_xml_parsing_with_mocked_http(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.sources.torznab"),
            settings={"torznab_enabled": "true", "torznab_url": "http://127.0.0.1:9696/1", "torznab_apikey": "abc"},
        ) as ctx:
            from resources.lib.mediacore.models import MediaItem

            src = ctx.torznab.TorznabSource()
            xml_payload = b"""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">
              <channel>
                <item>
                  <title>Dune.Part.Two.2024.1080p.Castellano.x265</title>
                  <link>magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</link>
                  <torznab:attr name="seeders" value="150"/>
                  <torznab:attr name="peers" value="200"/>
                  <torznab:attr name="size" value="4294967296"/>
                  <torznab:attr name="infohash" value="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"/>
                  <torznab:attr name="indexer" value="Mejortorrent"/>
                </item>
              </channel>
            </rss>"""
            src.http.get = lambda _url, timeout=7.0: (xml_payload, 200)
            item = MediaItem(media_type="movie", title="Dune", year=2024, ids={"imdb": "tt15239678"})
            releases = src.search(item)
            self.assertEqual(len(releases), 1)
            self.assertEqual(releases[0].seeds, 150)
            self.assertEqual(releases[0].info_hash, "a" * 40)
            self.assertIn("Mejortorrent", releases[0].source_name)

    def test_http_client_rejects_oversized_response(self):
        from resources.lib.mediacore.core.http_client import _read_bounded

        class _FakeResp:
            def __init__(self, chunks):
                self._chunks = list(chunks)

            def read(self, _n):
                return self._chunks.pop(0) if self._chunks else b""

        with self.assertRaises(ValueError):
            _read_bounded(_FakeResp([b"x" * 100, b"y" * 100]), max_bytes=150)

    def test_stremio_filters_aiostreamserror_meta(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.stremio")) as ctx:
            client = ctx.stremio.StremioClient()
            client._get = lambda _url, timeout=None: {
                "metas": [
                    {"id": "aiostreamserror.123", "name": "Error"},
                    {"id": "tt1234567", "name": "Valid Movie"},
                ]
            }
            items = client.get_catalog("https://addon.example", "movie", "top")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["id"], "tt1234567")
            client.cache.close()

    def test_elementum_cancel_http_200_does_not_relaunch_and_cleans_up(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.mediacore.playback.elementum",
                "resources.lib.mediacore.playback.manager",
            ),
            settings={"download_playback_enabled": "false", "torrent_engine": "Elementum"},
        ) as ctx:
            from unittest.mock import patch
            from resources.lib.mediacore.models import StreamRelease

            prov = ctx.elementum.ElementumProvider()
            prov.is_alive = lambda timeout=None: True
            target_hash = "46f42952f650b0d0bc2cc8aa5a5edb99118553d9"
            stale_hash = "92042d0b168998df9ac858d4dcdf9ba900d0f85f"
            triggered = []

            def fake_list(path, timeout=1.5):
                if path == "/torrents/list":
                    return [
                        {"id": stale_hash, "info_hash": stale_hash, "status": "Downloading"},
                        {"id": target_hash, "info_hash": target_hash, "status": "Buffering"},
                    ]
                return None

            prov._api_get_json = fake_list
            prov._api_trigger = lambda path, timeout=1.5: triggered.append(path) or True

            class _FakeCancelResp:
                headers = {}

                def read(self, _n=-1):
                    return b"User cancelled"

            class _FakeOpener:
                addheaders = []

                def open(self, _url, timeout=300):
                    return _FakeCancelResp()

            with patch("urllib.request.build_opener", return_value=_FakeOpener()):
                rel = StreamRelease(title="Modern Family S01E01", info_hash=target_hash)
                res = prov.resolve(rel)

            self.assertFalse(res.success)
            self.assertTrue(res.cancelled_by_user)
            self.assertEqual(res.url, "")
            self.assertIn(f"/torrents/delete/{stale_hash}?files=false", triggered)
            self.assertIn(f"/torrents/delete/{target_hash}?files=false", triggered)

            # PlaybackManager must respect cancelled_by_user and NOT fall back to TorrServer
            db_path = os.path.join(ctx.env.profile_dir, "test_elem_cancel.db")
            cache = ctx.cache.CacheDB(db_path=db_path)
            pm = ctx.manager.PlaybackManager(cache=cache)
            pm.elementum = prov
            torr_called = []
            pm.torrserver.is_alive = lambda timeout=None: True
            pm.torrserver.resolve = lambda _r: torr_called.append(True)
            with patch("urllib.request.build_opener", return_value=_FakeOpener()):
                pm_res = pm.resolve(rel, confirm_p2p=lambda: True)
            self.assertFalse(pm_res.success)
            self.assertTrue(pm_res.cancelled_by_user)
            self.assertEqual(torr_called, [])
            cache.close()

    def test_elementum_auto_resumes_paused_fastresume_during_buffering(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.playback.elementum"),
            settings={"download_playback_enabled": "false"},
        ) as ctx:
            import threading
            from resources.lib.mediacore.models import StreamRelease

            prov = ctx.elementum.ElementumProvider()
            target_hash = "46f42952f650b0d0bc2cc8aa5a5edb99118553d9"
            resumed_event = threading.Event()
            triggered = []

            prov._api_get_json = lambda _p, timeout=1.5: [
                {"id": target_hash, "info_hash": target_hash, "status": "Paused"}
            ]

            def fake_trigger(path, timeout=1.5):
                triggered.append(path)
                if path == f"/torrents/resume/{target_hash}":
                    resumed_event.set()
                return True

            prov._api_trigger = fake_trigger
            stop_event, _stalled, _t = prov._start_elementum_watchdog(target_hash, poll_interval=0.05)
            try:
                self.assertTrue(resumed_event.wait(1.5))
                self.assertIn(f"/torrents/resume/{target_hash}", triggered)
            finally:
                stop_event.set()

    def test_elementum_watchdog_detects_stall_and_falls_back_to_torrserver(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.mediacore.playback.elementum",
                "resources.lib.mediacore.playback.manager",
            ),
            settings={"download_playback_enabled": "false", "torrent_engine": "Elementum"},
        ) as ctx:
            from resources.lib.mediacore.models import PlaybackResult, StreamRelease

            prov = ctx.elementum.ElementumProvider()
            target_hash = "92042d0b168998df9ac858d4dcdf9ba900d0f85f"
            deleted = []

            prov._api_get_json = lambda _p, timeout=1.5: [
                {
                    "id": target_hash,
                    "info_hash": target_hash,
                    "status": "Downloading",
                    "progress": 0,
                    "download_rate": 0,
                    "seeders": 0,
                }
            ]
            prov._api_trigger = lambda path, timeout=1.5: deleted.append(path) or True

            stop_event, stalled_event, _t = prov._start_elementum_watchdog(
                target_hash,
                poll_interval=0.05,
                zero_rate_stall_secs=0.2,
                zero_seed_stall_secs=0.12,
            )
            try:
                self.assertTrue(stalled_event.wait(1.5))
                self.assertIn(f"/torrents/delete/{target_hash}?files=false", deleted)
            finally:
                stop_event.set()

            # PlaybackManager should fall back to active TorrServer when Elementum stalled (not user-cancelled)
            db_path = os.path.join(ctx.env.profile_dir, "test_elem_stall.db")
            cache = ctx.cache.CacheDB(db_path=db_path)
            pm = ctx.manager.PlaybackManager(cache=cache)
            pm.elementum.resolve = lambda r: PlaybackResult(
                success=False,
                provider="Elementum",
                title=r.title,
                error="Torrent atascado (0 B/s)",
                stalled=True,
                cancelled_by_user=False,
            )
            pm.torrserver.is_alive = lambda timeout=None: True
            pm.torrserver.resolve = lambda r: PlaybackResult(
                success=True,
                url="http://127.0.0.1:8090/stream/ep.mkv?index=1&play",
                provider="TorrServer",
                title=r.title,
            )
            notices = []
            rel = StreamRelease(title="Modern Family S01E01", info_hash=target_hash)
            res = pm.resolve(rel, confirm_p2p=lambda: True, notify_fn=notices.append)
            self.assertTrue(res.success)
            self.assertEqual(res.provider, "TorrServer")
            self.assertTrue(any("TorrServer" in n for n in notices))
            cache.close()

    def test_fastresume_cleanup_and_elementum_buffer_tuning(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.dependencies"),
            settings={"elementum_auto_config": "true", "download_playback_enabled": "false"},
        ) as ctx:
            import xml.etree.ElementTree as ET
            import xbmcvfs

            settings_dir = xbmcvfs.translatePath("special://profile/addon_data/plugin.video.elementum")
            os.makedirs(settings_dir, exist_ok=True)
            settings_path = os.path.join(settings_dir, "settings.xml")
            custom_elem_root = os.path.join(xbmcvfs.translatePath("special://temp/"), "custom_elementum")
            custom_torrents_dir = os.path.join(custom_elem_root, "torrents")
            os.makedirs(custom_torrents_dir, exist_ok=True)
            with open(settings_path, "w", encoding="utf-8") as fh:
                fh.write(
                    f'<settings version="2">'
                    f'<setting id="connections_limit">50</setting>'
                    f'<setting id="torrents_path">{custom_torrents_dir}</setting>'
                    f'</settings>'
                )

            ctx.dependencies.ensure_elementum_config()
            tree = ET.parse(settings_path)
            vals = {s.get("id"): s.text for s in tree.getroot().findall("setting")}
            self.assertEqual(vals.get("auto_kodi_buffer_size"), "false")
            self.assertEqual(vals.get("buffer_size"), "35")
            self.assertEqual(vals.get("buffer_timeout"), "60")
            self.assertEqual(vals.get("connections_limit"), "120")
            self.assertEqual(vals.get("keep_downloading"), "2")
            self.assertEqual(vals.get("magnet_resolve_timeout"), "45")
            self.assertEqual(vals.get("autoload_torrents"), "false")
            self.assertEqual(vals.get("autoload_torrents_paused"), "false")

            torrents_dir = xbmcvfs.translatePath("special://temp/elementum_torrents")
            os.makedirs(torrents_dir, exist_ok=True)
            h = "46f42952f650b0d0bc2cc8aa5a5edb99118553d9"
            fr_file = os.path.join(torrents_dir, f"{h}.fastresume")
            tor_file = os.path.join(torrents_dir, f"{h}.torrent")
            parent_file = os.path.join(custom_elem_root, f".{h}.file")
            with open(fr_file, "wb") as f:
                f.write(b"pausedi1e")
            with open(tor_file, "wb") as f:
                f.write(b"d8:announce0:e")
            with open(parent_file, "wb") as f:
                f.write(b"")

            removed = ctx.dependencies.cleanup_elementum_fastresume(h)
            self.assertEqual(removed, 3)
            self.assertFalse(os.path.exists(fr_file))
            self.assertFalse(os.path.exists(tor_file))
            self.assertFalse(os.path.exists(parent_file))

            # Verify service.py orphaned temp download cleanup works (os imported)
            import importlib
            srv_mod = importlib.import_module("service")
            importlib.reload(srv_mod)
            dl_dir = xbmcvfs.translatePath("special://temp/elementum_downloads")
            os.makedirs(dl_dir, exist_ok=True)
            orphan_mkv = os.path.join(dl_dir, "orphan.mkv")
            with open(orphan_mkv, "wb") as f:
                f.write(b"0" * 1024)
            svc = srv_mod.StremioService()
            svc._clean_abandoned_torrents()
            self.assertFalse(os.path.exists(orphan_mkv))
            svc.cache.close()

    def test_dht_strict_title_and_episode_matching_blocks_unrelated_torrents(self):
        from resources.lib.mediacore.models import MediaItem
        from resources.lib.mediacore.sources.dht import DhtSource, release_matches_media, strip_episode_suffix

        self.assertEqual(strip_episode_suffix("12 12 12 S01E05"), "12 12 12")
        self.assertFalse(
            release_matches_media(
                "12.Monkeys.S01E05.HDTV.x264-KILLERS[ettv]",
                ["12 12 12"],
                season=1,
                episode=5,
            )
        )
        self.assertFalse(
            release_matches_media(
                "Big.Zuus.12.Dishes.in.12.Hours.S01E05.HDTV.x264-TORRENTGALAXY",
                ["12 12 12"],
                season=1,
                episode=5,
            )
        )
        self.assertFalse(
            release_matches_media(
                "Krapopolis S01E05 12 Angry Goat Herders 1080p HULU WEB-DL",
                ["12 12 12"],
                season=1,
                episode=5,
            )
        )
        self.assertTrue(
            release_matches_media(
                "12.12.12.S01E05.1080p.WEB-DL.DDP5.1.H.264",
                ["12 12 12"],
                season=1,
                episode=5,
            )
        )
        self.assertTrue(
            release_matches_media(
                "ALF Complete Series (S01 - S04) 1080p x264 Phun Psyz",
                ["ALF"],
                season=1,
                episode=14,
            )
        )

        src = DhtSource()
        seen_queries = []
        src._client.search = lambda q, category="series": (
            seen_queries.append(q)
            or [
                {"title": "12.Monkeys.S01E05.HDTV.x264\nS:80 | 300 MB", "infoHash": "a" * 40, "seeds": 80},
                {"title": "12.12.12.S01E05.1080p.WEB-DL\nS:45 | 1.2 GB", "infoHash": "b" * 40, "seeds": 45},
            ]
        )
        item = MediaItem(
            media_type="series",
            title="12 12 12 S01E05",
            season=1,
            episode=5,
            ids={"imdb": "tt32375763"},
        )
        out = src.search(item)
        self.assertEqual(seen_queries, ["12 12 12 S01E05"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].info_hash, "b" * 40)

    def test_stremio_trackers_preserved_and_dead_cometa_pruned(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.stremio"),
            settings={"stremio_addons": "https://torrentio.strem.fun;;https://cometa.stremx.net"},
        ) as ctx:
            from resources.lib.mediacore.models import StreamRelease

            urls = ctx.config.Config.stremio_addon_urls()
            self.assertIn("https://torrentio.strem.fun", urls)
            self.assertTrue(all("cometa.stremx.net" not in u for u in urls))

            rel = StreamRelease(
                title="Sample.Movie.2025.1080p",
                info_hash="c" * 40,
                extra={
                    "sources": [
                        "dht:" + ("c" * 40),
                        "tracker:http://custom.tracker.example:8080/announce",
                    ]
                },
            )
            self.assertIn("custom.tracker.example", rel.magnet_uri)

            # Authoritative 404/403 must not fall back to requests or curl
            client = ctx.stremio.StremioClient()
            fallbacks = []
            client._get_urllib = lambda _u, _t: ctx.stremio._AUTHORITATIVE_HTTP_FAIL
            client._get_requests = lambda _u, _t: fallbacks.append("requests")
            client._get_curl = lambda _u, _t: fallbacks.append("curl")
            self.assertIsNone(client._get("https://peerflix.mov/stream/series/tt1:1:1.json"))
            self.assertEqual(fallbacks, [])
            client.cache.close()

    def test_torrserver_stalled_without_metadata_returns_clean_error_and_removes_torrent(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.playback.torrserver"),
            settings={"torrent_preflight_check": "true"},
        ) as ctx:
            import json as jsonlib
            from unittest.mock import patch
            from resources.lib.mediacore.models import StreamRelease

            prov = ctx.torrserver.TorrServerProvider(sleep_fn=lambda _s: None)
            prov.is_alive = lambda timeout=None: True
            actions = []

            class _FakeResp:
                headers = {}

                def __init__(self, body: bytes):
                    self._body = body

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, _n=-1):
                    return self._body

            def fake_urlopen(req, timeout=2.0):
                body = jsonlib.loads((req.data or b"{}").decode("utf-8"))
                act = body.get("action")
                actions.append(act)
                if act == "get":
                    return _FakeResp(b'{"file_stats": []}')
                return _FakeResp(b"{}")

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                rel = StreamRelease(title="Dead.Swarm.S01E05", info_hash="d" * 40)
                res = prov.resolve(rel)

            self.assertFalse(res.success)
            self.assertTrue(res.stalled)
            self.assertIn("rem", actions)

    def test_torrserver_extends_probe_while_preload_advances_and_succeeds(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.playback.torrserver"),
            settings={"torrent_preflight_check": "true"},
        ) as ctx:
            import json as jsonlib
            from unittest.mock import patch
            from resources.lib.mediacore.models import StreamRelease

            prov = ctx.torrserver.TorrServerProvider(sleep_fn=lambda _s: None)
            prov.is_alive = lambda timeout=None: True
            stream_attempts = [0]
            prog_msgs = []
            seen_timeouts = []

            class _FakeResp:
                headers = {}

                def __init__(self, body: bytes):
                    self._body = body
                    self._pos = 0

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    if self._pos >= len(self._body):
                        return b""
                    if n is None or n < 0:
                        chunk = self._body[self._pos:]
                    else:
                        chunk = self._body[self._pos:self._pos + n]
                    self._pos += len(chunk)
                    return chunk

            def fake_urlopen(req, timeout=2.0):
                if "/stream/" in req.full_url:
                    seen_timeouts.append(timeout)
                    stream_attempts[0] += 1
                    if stream_attempts[0] < 3:
                        raise TimeoutError("timed out during preload")
                    return _FakeResp(b"\x1a\x45\xdf\xa3" + (b"\x00" * 65532))
                body = jsonlib.loads((req.data or b"{}").decode("utf-8"))
                if body.get("action") == "get":
                    return _FakeResp(jsonlib.dumps({
                        "file_stats": [{"id": 1, "path": "Movie.2025.mkv", "length": 1_500_000_000}],
                        "preloaded_bytes": stream_attempts[0] * 6_000_000,
                        "preload_size": 20_000_000,
                        "download_speed": 2_500_000,
                        "active_peers": 12,
                    }).encode("utf-8"))
                return _FakeResp(b"{}")

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                rel = StreamRelease(title="Healthy.Movie.2025", info_hash="e" * 40)
                res = prov.resolve(rel, on_progress=lambda _p, m: prog_msgs.append(m))

            self.assertTrue(res.success)
            self.assertGreaterEqual(seen_timeouts[0], 12.0)
            self.assertTrue(any("Preloading TorrServer" in m for m in prog_msgs), prog_msgs)

    def test_elementum_watchdog_respects_metadata_grace_for_finding_peers(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.playback.elementum"),
            settings={"download_playback_enabled": "false"},
        ) as ctx:
            import time as timelib

            prov = ctx.elementum.ElementumProvider()
            target_hash = "7" * 40
            prov._api_get_json = lambda _p, timeout=1.5: [
                {
                    "id": target_hash,
                    "info_hash": target_hash,
                    "status": "Finding peers",
                    "progress": 0,
                    "download_rate": 0,
                    "seeders": 0,
                }
            ]
            prov._api_trigger = lambda _p, timeout=1.5: True
            stop_event, stalled_event, _t = prov._start_elementum_watchdog(
                target_hash,
                poll_interval=0.04,
                zero_rate_stall_secs=0.2,
                zero_seed_stall_secs=0.12,
                metadata_grace_secs=0.5,
            )
            try:
                timelib.sleep(0.22)
                self.assertFalse(stalled_event.is_set())
            finally:
                stop_event.set()


if __name__ == "__main__":
    unittest.main()
