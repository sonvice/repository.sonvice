# -*- coding: utf-8 -*-
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class _FakeHTTPResp:
    def __init__(self, body_bytes):
        self._buf = io.BytesIO(body_bytes)

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestIntroDBAndMultiSubtitles(unittest.TestCase):
    def test_parse_segments_v4_and_legacy(self):
        with install_kodi_stubs(reload=("resources.lib.introdb",)) as ctx:
            introdb = ctx.introdb

            v4 = {
                "tvdb_id": 169,
                "intro": [{"start_ms": 12000, "end_ms": 75000}],
                "recap": [{"start_ms": 1000, "end_ms": 11000}],
                "credits": [{"start_ms": 2500000, "end_ms": 2600000}],
                "preview": [],
            }
            parsed_v4 = introdb.parse_segments_payload(v4)
            self.assertEqual(parsed_v4["intro"], (12.0, 75.0))
            self.assertEqual(parsed_v4["recap"], (1.0, 11.0))
            self.assertEqual(parsed_v4["credits"], (2500.0, 2600.0))

            legacy = {
                "intro": {"start_sec": 5.5, "end_sec": 45.25},
                "recap": {"start_sec": 0.0, "end_sec": 1.0},  # < 3s ignored
            }
            parsed_legacy = introdb.parse_segments_payload(legacy)
            self.assertEqual(parsed_legacy, {"intro": (5.5, 45.25)})

    def test_fetch_episode_segments_fallback_and_cache(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb")
        ) as ctx:
            introdb = ctx.introdb
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "intro.db"))
            calls = []

            def fake_get(url, timeout=3.0):
                calls.append(url)
                if "api.theintrodb.org" in url:
                    raise OSError("timeout")
                return {"intro": {"start_sec": 10.0, "end_sec": 65.0}}

            try:
                segs = introdb.fetch_episode_segments(
                    imdb_id="tt0903747",
                    season=1,
                    episode=1,
                    cache=cache,
                    http_get_fn=fake_get,
                )
                self.assertEqual(segs, {"intro": (10.0, 65.0)})
                self.assertEqual(len(calls), 2)

                # Second call hits CacheDB without network
                segs_cached = introdb.fetch_episode_segments(
                    imdb_id="tt0903747",
                    season=1,
                    episode=1,
                    cache=cache,
                    http_get_fn=fake_get,
                )
                self.assertEqual(segs_cached, {"intro": (10.0, 65.0)})
                self.assertEqual(len(calls), 2)
            finally:
                cache.close()

    def test_find_active_segment_boundaries(self):
        with install_kodi_stubs(reload=("resources.lib.introdb",)) as ctx:
            introdb = ctx.introdb
            segs = {"recap": (0.0, 20.0), "intro": (25.0, 85.0)}

            self.assertEqual(introdb.find_active_segment(segs, 5.0), ("recap", 0.0, 20.0))
            self.assertIsNone(introdb.find_active_segment(segs, 5.0, allow_recap=False))
            self.assertEqual(introdb.find_active_segment(segs, 30.0), ("intro", 25.0, 85.0))
            self.assertIsNone(introdb.find_active_segment(segs, 83.5))  # within 2s of end
            self.assertIsNone(introdb.find_active_segment(segs, 30.0, skipped_types={"intro"}))

    def test_playback_monitor_auto_skip_and_no_double_skip(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb", "service"),
            settings={"skip_intro_mode": "Auto", "skip_recap_enabled": "true"},
        ) as ctx:
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "svc.db"))
            try:
                mon = ctx.service.PlaybackMonitor(cache)
                mon._playing = True
                mon._intro_segments = {"intro": (10.0, 70.0)}
                seeks = []
                mon.isPlaying = lambda: True
                mon.getTime = lambda: 15.0
                mon.seekTime = lambda t: seeks.append(t)

                mon._check_skip_segments()
                self.assertEqual(seeks, [70.0])

                # Calling again in the same window must not seek a second time
                mon._check_skip_segments()
                self.assertEqual(seeks, [70.0])
            finally:
                cache.close()

    def test_playback_monitor_ask_mode_and_disabled(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb", "service"),
            settings={"skip_intro_mode": "Preguntar"},
        ) as ctx:
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "svc_ask.db"))
            try:
                mon = ctx.service.PlaybackMonitor(cache)
                mon._playing = True
                mon._intro_segments = {"intro": (10.0, 70.0), "recap": (0.0, 9.0)}
                seeks = []
                mon.isPlaying = lambda: True
                mon.getTime = lambda: 20.0
                mon.seekTime = lambda t: seeks.append(t)

                with patch.object(ctx.service.xbmcgui.Dialog, "yesno", return_value=False):
                    mon._check_skip_segments()
                self.assertEqual(seeks, [])
                self.assertIn("intro", mon._skipped_segments)

                # Confirming recap skips to 9.0
                mon.getTime = lambda: 3.0
                with patch.object(ctx.service.xbmcgui.Dialog, "yesno", return_value=True):
                    mon._check_skip_segments()
                self.assertEqual(seeks, [9.0])
            finally:
                cache.close()

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb", "service"),
            settings={"skip_intro_mode": "Desactivado"},
        ) as ctx:
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "svc_off.db"))
            try:
                mon = ctx.service.PlaybackMonitor(cache)
                mon._playing = True
                mon._intro_segments = {"intro": (10.0, 70.0)}
                seeks = []
                mon.isPlaying = lambda: True
                mon.getTime = lambda: 20.0
                mon.seekTime = lambda t: seeks.append(t)
                mon._check_skip_segments()
                self.assertEqual(seeks, [])
                self.assertEqual(mon._skipped_segments, set())
            finally:
                cache.close()

    def test_subtitles_fallback_when_primary_lacks_target_language(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.subtitles"),
            settings={
                "subs_addon_url": "https://primary.subs.test/manifest.json",
                "subs_fallback_url": "https://fallback.subs.test/manifest.json",
                "priority_lang_1": "es",
            },
        ) as ctx:
            submod = ctx.subtitles
            seen_endpoints = []

            def fake_urlopen(req, timeout=6):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                seen_endpoints.append(url)
                if "primary.subs.test" in url:
                    payload = {"subtitles": [{"id": "1", "lang": "eng", "url": "https://cdn/en.srt"}]}
                elif "fallback.subs.test" in url:
                    payload = {"subtitles": [{"id": "2", "lang": "spa", "url": "https://cdn/es.srt"}]}
                else:
                    payload = {"subtitles": []}
                return _FakeHTTPResp(json.dumps(payload).encode("utf-8"))

            with patch.object(submod.urllib.request, "urlopen", side_effect=fake_urlopen):
                subs = submod.fetch_subtitles_rich("tt1234567", media_type="movie", priority_langs=["es", "en"])

            self.assertTrue(any("primary.subs.test/subtitles/movie/tt1234567.json" in u for u in seen_endpoints))
            self.assertTrue(any("fallback.subs.test/subtitles/movie/tt1234567.json" in u for u in seen_endpoints))
            self.assertEqual(subs[0]["iso1"], "es")
            self.assertEqual(subs[0]["url"], "https://cdn/es.srt")

    def test_vtt_to_srt_and_download_auto_conversion(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.subtitles"),
        ) as ctx:
            submod = ctx.subtitles
            sample_vtt = (
                "WEBVTT\n\n"
                "NOTE comment\n\n"
                "00:01.500 --> 00:04.250 align:middle\n"
                "Hola mundo\n\n"
                "01:02:03.000 --> 01:02:05.500\n"
                "Segunda linea\n"
            )
            srt = submod.vtt_to_srt(sample_vtt)
            self.assertIn("1\n00:00:01,500 --> 00:00:04,250\nHola mundo", srt)
            self.assertIn("2\n01:02:03,000 --> 01:02:05,500\nSegunda linea", srt)

            with patch.object(
                submod.urllib.request,
                "urlopen",
                return_value=_FakeHTTPResp(sample_vtt.encode("utf-8")),
            ):
                path = submod.download_subtitle_file("https://cdn/test.vtt", "test_vtt.srt")
            self.assertIsNotNone(path)
            with open(path, "r", encoding="utf-8") as fh:
                saved = fh.read()
            self.assertNotIn("WEBVTT", saved)
            self.assertIn("00:00:01,500 --> 00:00:04,250", saved)

    def test_dual_1to1_translated_srt_preserves_exact_timestamps_and_caches(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.subtitles"),
            settings={"subs_language": "es", "subs_dual_translate": "true"},
        ) as ctx:
            submod = ctx.subtitles
            en_srt = (
                "1\n00:00:12,340 --> 00:00:15,100\nMaybe there's a chance\nI can find some ribbon\n\n"
                "2\n00:00:16,000 --> 00:00:18,500\nGood idea\n"
            )
            calls = []

            def fake_translate(lines, target_lang="es", source_lang="en"):
                calls.append((list(lines), target_lang, source_lang))
                mapping = {
                    "Maybe there's a chance I can find some ribbon": "Quizas pueda encontrar algo de cinta",
                    "Good idea": "Buena idea",
                }
                return [mapping.get(x, x) for x in lines]

            en_path = os.path.join(ctx.env.profile_dir, "alf_s01e01.en.srt")
            with open(en_path, "w", encoding="utf-8") as fh:
                fh.write(en_srt)

            dual_path = submod.build_translated_dual_srt_file(
                en_path,
                target_lang="es",
                source_lang="en",
                translate_batch_fn=fake_translate,
            )
            self.assertIsNotNone(dual_path)
            self.assertEqual(len(calls), 1)
            with open(dual_path, "r", encoding="utf-8") as fh:
                content = fh.read()

            # Exact original timestamps preserved (0 ms desync)
            self.assertIn("00:00:12,340 --> 00:00:15,100", content)
            self.assertIn('<font color="#B0BEC5">Quizas pueda encontrar algo de cinta</font>\nMaybe there\'s a chance\nI can find some ribbon', content)
            self.assertIn("00:00:16,000 --> 00:00:18,500", content)
            self.assertIn('<font color="#B0BEC5">Buena idea</font>\nGood idea', content)

            # Second call reuses cached file without calling translator again
            dual_path_2 = submod.build_translated_dual_srt_file(
                en_path,
                target_lang="es",
                source_lang="en",
                translate_batch_fn=fake_translate,
            )
            self.assertEqual(dual_path_2, dual_path)
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
