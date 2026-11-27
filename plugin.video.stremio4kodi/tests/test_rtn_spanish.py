# -*- coding: utf-8 -*-
import os
import sys
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib import spanish, textutil
from resources.lib.rtn import RTN


class TestRTNAndSpanish(unittest.TestCase):
    def test_rtn_parse_extracts_quality_hdr_codec_audio_and_spanish(self):
        stream = {
            "name": "[RD+] Torrentio\n4K",
            "title": "Dune.Part.Two.2024.2160p.UHD.BluRay.DV.HDR10+.HEVC.Atmos.7.1.Castellano-GRP\n👤 120 💾 18.5 GB",
        }
        meta = RTN.parse(stream)
        self.assertEqual(meta["resolution"], "4K")
        self.assertEqual(meta["codec"], "HEVC")
        self.assertEqual(meta["audio"], "Atmos 7.1")
        self.assertEqual(meta["language"], "CAST")
        self.assertTrue(meta["is_rd"])
        self.assertEqual(meta["seeds"], 120)

    def test_rtn_format_label_has_no_emojis(self):
        stream = {
            "name": "Comet\n1080p",
            "title": "🎬 Pelicula.2024.1080p.Dual.WEB-DL.x265.EAC3.5.1\n👤 50 💾 4.2 GB",
        }
        label = RTN.format_label(stream)
        self.assertNotIn("🎬", label)
        self.assertNotIn("👤", label)
        self.assertNotIn("💾", label)
        self.assertIn("1080p", label)

    def test_spanish_detection_variants(self):
        self.assertEqual(spanish.detect_spanish("Movie.2024.Castellano.1080p")["variant"], "CAST")
        self.assertEqual(spanish.detect_spanish("Movie.2024.Latino.1080p")["variant"], "LAT")
        self.assertEqual(spanish.detect_spanish("Movie.2024.Dual.ES-EN")["variant"], "DUAL")
        self.assertEqual(spanish.detect_spanish("Movie.2024.VOSE.Sub.Esp")["variant"], "VOSE")
        self.assertTrue(spanish.detect_spanish("Movie.2024.VOSE.Sub.Esp")["is_sub_only"])


if __name__ == "__main__":
    unittest.main()
