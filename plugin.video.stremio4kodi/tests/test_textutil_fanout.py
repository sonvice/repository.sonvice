# -*- coding: utf-8 -*-
import os
import sys
import time
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib import fanout, textutil


class TestTextUtil(unittest.TestCase):
    def test_clean_text_strips_emojis_preserves_spanish_accents(self):
        raw = "🎬 Película en Español — acción 100% 🔥⚡"
        cleaned = textutil.clean_text(raw)
        self.assertEqual(cleaned, "Película en Español — acción 100%")

    def test_escape_label_neutralizes_nested_kodi_markup_and_infolabels(self):
        raw = "[[B]B][COLOR red]Evil[/COLOR] $$INFO[System.ProfileName] $LOCALIZE[123]"
        escaped = textutil.escape_label(raw)
        self.assertNotIn("[B]", escaped)
        self.assertNotIn("[COLOR", escaped)
        self.assertNotIn("$INFO[", escaped)
        self.assertNotIn("$LOCALIZE[", escaped)
        self.assertIn("Evil", escaped)

    def test_safe_url_for_log_redacts_tokens_and_credentials(self):
        self.assertEqual(
            textutil.safe_url_for_log("https://user:pass@api.example.com:8443/path?apikey=SECRET&k=123#frag"),
            "https://api.example.com:8443",
        )
        self.assertEqual(textutil.safe_url_for_log("not-a-url"), "<invalid-url>")
        self.assertEqual(textutil.safe_url_for_log(None), "<invalid-url>")

    def test_validate_http_url(self):
        self.assertEqual(
            textutil.validate_http_url("HTTPS://Example.COM/manifest.json"),
            "https://example.com/manifest.json",
        )
        with self.assertRaises(ValueError):
            textutil.validate_http_url("https://example.com/manifest.json#top")
        with self.assertRaises(ValueError):
            textutil.validate_http_url("ftp://example.com/file")
        with self.assertRaises(ValueError):
            textutil.validate_http_url("https://user:secret@example.com/")

    def test_sanitize_user_error_never_leaks_urls(self):
        msg = textutil.sanitize_user_error(TimeoutError("timed out connecting to https://secret.token/?k=1"))
        self.assertNotIn("secret.token", msg)
        self.assertIn("Tiempo de espera", msg)


class TestFanout(unittest.TestCase):
    def test_map_bounded_preserves_input_order(self):
        def _slow(x):
            time.sleep(0.03 * (4 - x))
            return x * 10

        out = fanout.map_bounded(_slow, [1, 2, 3, 4], max_workers=4)
        self.assertEqual(out, [10, 20, 30, 40])

    def test_map_bounded_empty(self):
        self.assertEqual(fanout.map_bounded(lambda x: x, [], max_workers=4), [])

    def test_map_bounded_propagates_exception(self):
        def _boom(x):
            if x == 2:
                raise RuntimeError("boom")
            return x

        with self.assertRaises(RuntimeError):
            fanout.map_bounded(_boom, [1, 2, 3], max_workers=2)

    def test_collect_bounded_isolates_failing_items(self):
        def _flaky(x):
            if x == 2:
                raise ValueError("bad source")
            return x * 2

        errors = []
        out = fanout.collect_bounded(_flaky, [1, 2, 3], max_workers=2, on_error=lambda it, exc: errors.append(it))
        self.assertEqual(out, [2, 6])
        self.assertEqual(errors, [2])


if __name__ == "__main__":
    unittest.main()
