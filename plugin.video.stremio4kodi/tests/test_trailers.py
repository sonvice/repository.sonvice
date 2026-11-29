# -*- coding: utf-8 -*-
import importlib
import json
import os
import sys
import unittest
import urllib.request

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class _FakeHttpResp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, _limit=-1):
        return self._raw


_SAMPLE_IMDB_GRAPHQL = {
    "data": {
        "title": {
            "primaryVideos": {
                "edges": [
                    {
                        "node": {
                            "id": "vi111",
                            "name": {"value": "Behind the Scenes Clip"},
                            "contentType": {"displayName": {"value": "Clip"}},
                            "runtime": {"value": 65},
                            "thumbnail": {"url": "https://img.test/clip.jpg"},
                            "playbackURLs": [
                                {"displayName": {"value": "1080p"}, "url": "https://imdb-video.media-imdb.com/vi111/clip1080.mp4?Signature=secret", "videoMimeType": "MP4"},
                            ],
                        }
                    },
                    {
                        "node": {
                            "id": "vi222",
                            "name": {"value": "Final Trailer"},
                            "contentType": {"displayName": {"value": "Trailer"}},
                            "runtime": {"value": 152},
                            "thumbnail": {"url": "https://img.test/trailer.jpg"},
                            "playbackURLs": [
                                {"displayName": {"value": "AUTO"}, "url": "https://imdb-video.media-imdb.com/vi222/master.m3u8", "videoMimeType": "M3U8"},
                                {"displayName": {"value": "720p"}, "url": "https://imdb-video.media-imdb.com/vi222/720.mp4", "videoMimeType": "MP4"},
                                {"displayName": {"value": "1080p"}, "url": "https://imdb-video.media-imdb.com/vi222/1080.mp4?Expires=999", "videoMimeType": "MP4"},
                            ],
                        }
                    },
                ]
            }
        }
    }
}


class TestTrailers(unittest.TestCase):
    def test_imdb_direct_mp4_ranking_and_caching(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.trailers"),
            settings={"cache_enabled": "true"},
        ) as ctx:
            orig_urlopen = urllib.request.urlopen
            calls = []

            def _fake_urlopen(req, timeout=7.0):
                url_str = req.full_url if hasattr(req, "full_url") else str(req)
                if "graphql.imdb.com" not in url_str:
                    return orig_urlopen(req, timeout=timeout)
                calls.append(url_str)
                self.assertEqual(req.get_method(), "POST")
                return _FakeHttpResp(_SAMPLE_IMDB_GRAPHQL)

            try:
                urllib.request.urlopen = _fake_urlopen
                cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "tr.db"))
                client = ctx.trailers.TrailerClient(cache=cache)

                items = client.get_trailers(imdb_id="tt15239678")
                self.assertEqual(len(items), 2)
                # Trailer ranked ahead of Clip; progressive 1080p MP4 chosen ahead of M3U8 and 720p
                best = items[0]
                self.assertEqual(best["id"], "vi222")
                self.assertEqual(best["quality"], "1080p")
                self.assertEqual(best["mime"], "MP4")
                self.assertIn("1080.mp4", best["url"])
                self.assertTrue(best["is_direct"])
                self.assertEqual(len(calls), 1)

                # Cached on repeat call
                calls.clear()
                items_cached = client.get_trailers(imdb_id="tt15239678:1:2")
                self.assertEqual(len(items_cached), 2)
                self.assertEqual(calls, [])
                cache.close()
            finally:
                urllib.request.urlopen = orig_urlopen

    def test_tmdb_id_resolution_and_youtube_addon_fallback(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.trailers"),
            settings={"language": "es", "cache_enabled": "false"},
            cond_visibility={"System.AddonIsEnabled(plugin.video.tubed)": True},
        ) as ctx:
            orig_urlopen = urllib.request.urlopen

            class _StubTMDB:
                def get_external_ids(self, mt, tid):
                    return "tt9999999"

                def get_videos(self, mt, tid):
                    return [
                        {"site": "YouTube", "type": "Trailer", "key": "en_key", "iso_639_1": "en", "name": "Official Trailer", "official": True},
                        {"site": "YouTube", "type": "Trailer", "key": "es_key", "iso_639_1": "es", "name": "Trailer Español", "official": True},
                    ]

            try:
                # Simulate title with 0 IMDb videos -> falls back to TMDB Spanish trailer via Tubed
                urllib.request.urlopen = lambda req, timeout=7.0: _FakeHttpResp({"data": {"title": {"primaryVideos": {"edges": []}}}})
                cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "tr2.db"))
                client = ctx.trailers.TrailerClient(cache=cache)

                best = client.get_best_trailer(imdb_id="tmdb:693134", media_type="movie", tmdb_client=_StubTMDB())
                self.assertIsNotNone(best)
                self.assertEqual(best["id"], "es_key")
                self.assertEqual(best["url"], "plugin://plugin.video.tubed/?mode=play&video_id=es_key")
                cache.close()
            finally:
                urllib.request.urlopen = orig_urlopen

    def test_listitem_trailer_tag_play_routes_and_monitor_isolation(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui_async",
                "resources.lib.ui",
                "resources.lib.trailers",
                "resources.lib.router",
                "resources.lib.routes.common",
                "resources.lib.routes.streams",
            ),
            settings={"rt_enabled": "false", "tmdb_enabled": "false"},
        ) as ctx:
            orig_urlopen = urllib.request.urlopen
            try:
                urllib.request.urlopen = lambda req, timeout=7.0: _FakeHttpResp(_SAMPLE_IMDB_GRAPHQL)

                r = ctx.router.Router()
                r.base_url = "plugin://plugin.video.stremio4kodi/"
                r.handle = 30
                ctx.common.render_item_list(
                    r,
                    [{"id": "tt15239678", "imdb_id": "tt15239678", "name": "Dune: Part Two", "year": "2024", "poster": "https://img.test/p.jpg"}],
                    "movie",
                )
                self.assertEqual(len(ctx.env.directory_items), 1)
                _h, _u, li, _f = ctx.env.directory_items[0]
                # Native Kodi Info Dialog trailer property populated
                self.assertIn("action=play_trailer", li._info_tag.data.get("trailer", ""))
                # Context menu includes Ver Trailer
                self.assertEqual(li.context_menu[0][0], "Ver Trailer")

                # 1. Info Dialog invocation (handle >= 0, no mode=direct) -> setResolvedUrl
                r.dispatch(["plugin://plugin.video.stremio4kodi/", "31", "?action=play_trailer&imdb_id=tt15239678&media_type=movie&title=Dune"])
                self.assertEqual(len(ctx.env.resolved_urls), 1)
                res_handle, res_ok, res_li = ctx.env.resolved_urls[0]
                self.assertEqual(res_handle, 31)
                self.assertTrue(res_ok)
                self.assertIn("1080.mp4", res_li.path)

                # 2. Context menu / direct invocation -> Player().play() and PlaybackMonitor isolation
                r.cache.save_resume("tt0133093", "movie", "The Matrix", "", "tt0133093", 0, 0, 1800.0, 7200.0)
                r.cache.set("_playback_context", {"content_id": "tt0133093", "media_type": "movie", "title": "The Matrix"}, ttl=3600)

                r.dispatch(["plugin://plugin.video.stremio4kodi/", "-1", "?action=play_trailer&mode=direct&imdb_id=tt15239678&media_type=movie&title=Dune"])
                self.assertEqual(len(ctx.env.played_urls), 1)
                self.assertIn("1080.mp4", ctx.env.played_urls[0][0])

                srv_mod = importlib.import_module("service")
                importlib.reload(srv_mod)
                mon = srv_mod.PlaybackMonitor(r.cache)
                mon.onPlayBackStarted()
                self.assertFalse(mon._playing)
                mon._last_pos = 150.0
                mon._last_dur = 152.0
                mon.onPlayBackEnded()
                # Existing movie resume must remain completely untouched after trailer finishes
                saved = r.cache.get_resume("tt0133093")
                self.assertIsNotNone(saved)
                self.assertEqual(saved["position"], 1800.0)
                r.cache.close()
            finally:
                urllib.request.urlopen = orig_urlopen


if __name__ == "__main__":
    unittest.main()
