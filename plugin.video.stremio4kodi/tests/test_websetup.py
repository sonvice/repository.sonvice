# -*- coding: utf-8 -*-
import json
import os
import re
import sys
import urllib.error
import urllib.request
import unittest
import xml.etree.ElementTree as ET

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs

_EMOJI_RE = re.compile("[\U00010000-\U0010ffff\u2600-\u27bf]")


class TestWebSetupAndSkins(unittest.TestCase):
    def test_setup_server_auth_config_save_and_lockout(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.websetup.server"),
            settings={"torrent_engine": "TorrServer", "language": "es"},
        ) as ctx:
            srv = ctx.server.SetupServer(port=0)
            srv.start()
            try:
                base = f"http://127.0.0.1:{srv.port}"

                # Missing token -> 403
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(f"{base}/api/ping", timeout=3)
                self.assertEqual(cm.exception.code, 403)

                # Valid token -> /api/ping + /api/config + /api/save
                tok = srv.session_token
                with urllib.request.urlopen(f"{base}/api/ping?k={tok}", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(json.loads(resp.read().decode())["ok"])

                with urllib.request.urlopen(f"{base}/api/config?k={tok}", timeout=3) as resp:
                    cfg = json.loads(resp.read().decode())["config"]
                    self.assertEqual(cfg["torrent_engine"], "TorrServer")

                save_req = urllib.request.Request(
                    f"{base}/api/save?k={tok}",
                    data=json.dumps({"settings": {"torrent_engine": "Elementum"}, "close": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(save_req, timeout=3) as resp:
                    res = json.loads(resp.read().decode())
                    self.assertTrue(res["ok"])
                    self.assertEqual(ctx.env.settings["torrent_engine"], "Elementum")

                # Brute-force lockout after MAX_AUTH_FAILURES
                for _ in range(ctx.server.MAX_AUTH_FAILURES):
                    with self.assertRaises(urllib.error.HTTPError) as cm:
                        urllib.request.urlopen(f"{base}/api/ping?k=wrong", timeout=3)
                    self.assertEqual(cm.exception.code, 403)
                # Even valid token is rejected once locked out
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(f"{base}/api/ping?k={tok}", timeout=3)
                self.assertEqual(cm.exception.code, 403)
            finally:
                srv.stop()

    def test_qr_generated_in_writable_profile_dir(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.websetup.dialog")) as ctx:
            qr_path = ctx.dialog._get_temp_qr_path()
            try:
                self.assertTrue(qr_path.startswith(ctx.env.profile_dir))
                ctx.dialog.generate_qr_png("http://192.168.1.50:52025/?k=abc", qr_path)
                with open(qr_path, "rb") as f:
                    sig = f.read(8)
                self.assertEqual(sig, b"\x89PNG\r\n\x1a\n")
            finally:
                if os.path.exists(qr_path):
                    os.remove(qr_path)

    def test_skin_xmls_have_no_hardcoded_addon_paths_and_no_emojis(self):
        for res_dir in ("1080i", "720p"):
            xml_path = os.path.join(ADDON_ROOT, "resources", "skins", "Default", res_dir, "stremio4kodi_qr_setup.xml")
            with open(xml_path, "r", encoding="utf-8") as f:
                text = f.read()
            ET.fromstring(text)
            self.assertNotIn("special://home/addons/plugin.video.stremio4kodi", text)
            self.assertIsNone(_EMOJI_RE.search(text), f"Emoji found in {xml_path}")

    def test_settings_xml_valid_and_no_emojis(self):
        settings_path = os.path.join(ADDON_ROOT, "resources", "settings.xml")
        with open(settings_path, "r", encoding="utf-8") as f:
            text = f.read()
        ET.fromstring(text)
        self.assertIsNone(_EMOJI_RE.search(text), "Emoji found in settings.xml")


if __name__ == "__main__":
    unittest.main()
