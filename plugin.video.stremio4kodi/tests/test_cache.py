# -*- coding: utf-8 -*-
import os
import sys
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class TestCacheDB(unittest.TestCase):
    def test_cache_set_get_and_empty_rejection(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache")) as ctx:
            db_path = os.path.join(ctx.env.profile_dir, "cache.db")
            db = ctx.cache.CacheDB(db_path=db_path)

            db.set("empty_list", [])
            db.set("empty_metas", {"metas": []})
            self.assertIsNone(db.get("empty_list"))
            self.assertIsNone(db.get("empty_metas"))

            db.set("valid", {"ok": True}, ttl=60)
            self.assertEqual(db.get("valid"), {"ok": True})

            db.set("expired", {"old": 1}, ttl=-5)
            self.assertIsNone(db.get("expired"))
            db.close()

    def test_favorites_history_and_resume_bounds(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache")) as ctx:
            db_path = os.path.join(ctx.env.profile_dir, "cache2.db")
            db = ctx.cache.CacheDB(db_path=db_path)

            db.add_favorite("tt1234567", "movie", "Test Movie", "2025", "http://img")
            self.assertTrue(db.is_favorite("tt1234567"))
            self.assertEqual(len(db.get_favorites("movie")), 1)
            db.remove_favorite("tt1234567")
            self.assertFalse(db.is_favorite("tt1234567"))

            # Under 2% ignored; 50% saved; over 95% evicted
            db.save_resume("tt1", "movie", "M", "", "tt1", None, None, 1.0, 100.0)
            self.assertIsNone(db.get_resume("tt1"))

            db.save_resume("tt1", "movie", "M", "", "tt1", None, None, 50.0, 100.0)
            self.assertIsNotNone(db.get_resume("tt1"))

            db.save_resume("tt1", "movie", "M", "", "tt1", None, None, 96.0, 100.0)
            self.assertIsNone(db.get_resume("tt1"))
            db.close()

    def test_corrupt_database_is_backed_up_and_recreated(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache")) as ctx:
            db_path = os.path.join(ctx.env.profile_dir, "corrupt.db")
            with open(db_path, "wb") as f:
                f.write(b"NOT A VALID SQLITE FILE")

            db = ctx.cache.CacheDB(db_path=db_path)
            db.set("recovered", {"alive": True}, ttl=60)
            self.assertEqual(db.get("recovered"), {"alive": True})

            backups = [name for name in os.listdir(ctx.env.profile_dir) if name.startswith("corrupt.db.corrupt.")]
            self.assertEqual(len(backups), 1)
            db.close()


if __name__ == "__main__":
    unittest.main()
