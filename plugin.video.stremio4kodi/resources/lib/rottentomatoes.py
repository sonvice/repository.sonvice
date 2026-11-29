# -*- coding: utf-8 -*-
"""
Rotten Tomatoes & OMDB Client — Provides Tomatometer ratings, audience scores,
awards, and descriptions for movies and series with SQLite caching.
"""
import json
import time
import urllib.parse
import urllib.request
from resources.lib.cache import CacheDB
from resources.lib.config import Config
from resources.lib.fanout import collect_bounded
from resources.lib.logger import log

OMDB_API_KEYS = ["trilogy", "b790c0a5", "92791834", "e4776269"]


class RottenTomatoesClient:
    def __init__(self):
        self.cache = CacheDB()

    def get_info(self, title, year="", imdb_id="", media_type="movie", deadline=None):
        """
        Fetches Rotten Tomatoes score, Metascore, plot, and awards with caching.
        """
        if not Config.rt_enabled():
            return {}

        clean_title = (title or "").strip()
        clean_year = str(year or "").strip()[:4]
        clean_imdb = (imdb_id or "").strip()

        if clean_imdb.startswith("tmdb:"):
            clean_imdb = ""

        cache_key = f"rt_omdb:{clean_imdb or clean_title}:{clean_year}"
        if Config.cache_enabled():
            cached = self.cache.get(cache_key)
            if cached and isinstance(cached, dict):
                return cached

        if deadline is not None and time.monotonic() >= deadline:
            return {}

        info = self._fetch_from_api(clean_title, clean_year, clean_imdb, deadline=deadline)

        if Config.cache_enabled() and isinstance(info, dict):
            has_data = bool(info.get("rt_score") or info.get("metascore") or info.get("awards"))
            ttl_secs = 86400 * 7 if has_data else 86400
            self.cache.set(cache_key, info, ttl=ttl_secs)

        return info

    def _fetch_from_api(self, title, year, imdb_id, deadline=None):
        res = {
            "rt_score": "",
            "metascore": "",
            "plot": "",
            "awards": "",
            "rated": "",
            "box_office": ""
        }
        budget_end = deadline if deadline is not None else (time.monotonic() + 2.2)

        def _query_omdb(query_qs):
            for key in OMDB_API_KEYS:
                rem = budget_end - time.monotonic()
                if rem <= 0.15:
                    return False
                try:
                    url = f"https://www.omdbapi.com/?{query_qs}&apikey={key}"
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=min(1.2, rem)) as resp:
                        data = json.loads(resp.read(262144).decode("utf-8", errors="ignore"))
                        if data.get("Response") == "True":
                            self._extract_data(data, res)
                            return True
                        err_msg = str(data.get("Error") or "").lower()
                        if "not found" in err_msg or "incorrect imdb" in err_msg:
                            # Valid API response saying item doesn't exist: don't burn remaining keys
                            return True
                except Exception as e:
                    log(f"OMDb lookup error ({key}): {e}", level="debug")
            return False

        # 1. Try with IMDB ID
        if imdb_id and imdb_id.startswith("tt"):
            if _query_omdb(f"i={urllib.parse.quote(imdb_id)}"):
                return res

        # 2. Try with Title + Year
        if title and time.monotonic() < budget_end:
            q = urllib.parse.quote(title)
            y_param = f"&y={urllib.parse.quote(year)}" if year else ""
            _query_omdb(f"t={q}{y_param}")

        return res

    def _extract_data(self, data, out):
        for r in data.get("Ratings", []):
            if r.get("Source") == "Rotten Tomatoes":
                val = r.get("Value", "").replace("%", "").strip()
                out["rt_score"] = val
            elif r.get("Source") == "Metacritic":
                out["metascore"] = r.get("Value", "").strip()

        plot = data.get("Plot")
        if plot and plot != "N/A":
            out["plot"] = plot

        awards = data.get("Awards")
        if awards and awards != "N/A":
            out["awards"] = awards

        rated = data.get("Rated")
        if rated and rated != "N/A":
            out["rated"] = rated

        box_office = data.get("BoxOffice")
        if box_office and box_office != "N/A":
            out["box_office"] = box_office

    @staticmethod
    def format_rt_tag(rt_score):
        """
        Returns a formatted colored tag for the Kodi list item.
        """
        if not rt_score:
            return ""
        try:
            score_num = int(rt_score)
            if score_num >= 75:
                return f" [COLOR lime][RT {score_num}%][/COLOR]"
            elif score_num >= 60:
                return f" [COLOR yellow][RT {score_num}%][/COLOR]"
            else:
                return f" [COLOR lightgreen][RT {score_num}%][/COLOR]"
        except (ValueError, TypeError):
            return f" [COLOR yellow][RT {rt_score}][/COLOR]"

    def enrich_items(self, items):
        """
        Enriches a list of items with Rotten Tomatoes data in parallel within a strict 1.5s budget.
        """
        if not Config.rt_enabled() or not items:
            return items

        batch_deadline = time.monotonic() + 1.5

        def _enrich_single(it):
            title = it.get("original_title") or it.get("title") or it.get("name", "")
            year = it.get("year") or it.get("releaseInfo", "")
            imdb_id = it.get("imdb_id", "")
            media_type = it.get("media_type") or it.get("type", "movie")
            info = self.get_info(
                title=title,
                year=year,
                imdb_id=imdb_id,
                media_type=media_type,
                deadline=batch_deadline,
            )
            if info:
                if info.get("rt_score"):
                    it["rt_score"] = info["rt_score"]
                if info.get("plot") and (not it.get("description") or len(it.get("description")) < 10):
                    it["description"] = info["plot"]
                if info.get("awards"):
                    it["awards"] = info["awards"]
                if info.get("metascore"):
                    it["metascore"] = info["metascore"]
            return it

        collect_bounded(
            _enrich_single,
            items,
            max_workers=min(len(items), 8),
            on_error=lambda _it, exc: log(f"Error enriching item: {exc}", level="debug"),
        )
        return items
