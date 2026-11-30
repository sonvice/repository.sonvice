"""
DHT & Public Scrapers Source Provider
Parallel queries to Bitsearch, Apibay, and SolidTorrents with strict title/episode matching.
"""

import re
from typing import Iterable, List, Optional
import unicodedata
import urllib.parse

from resources.lib.dht_search import BitsearchClient
from resources.lib.logger import log
from resources.lib.mediacore.models import MediaItem, StreamRelease
from resources.lib.mediacore.sources.base import BaseSource

_TRAILING_EP_RE = re.compile(r"\s+\b(?:s\d{1,2}\s*e\d{1,3}|\d{1,2}x\d{1,3})\b.*$", re.I)
_HEAD_STOP_RE = re.compile(
    r"\b(?:"
    r"s\d{1,2}\s*e\d{1,3}|"
    r"s\d{1,2}(?:\s*-\s*s?\d{1,2})?|"
    r"\d{1,2}x\d{1,3}|"
    r"season\s*\d{1,2}|temporada\s*\d{1,2}|complete(?:\s+series)?|"
    r"2160p|1080p|720p|480p|4k|uhd|"
    r"web[\s._-]*dl|webrip|web|bluray|bdrip|brrip|hdrip|dvdrip|hdtv|remux|x264|x265|h264|h265|hevc"
    r")\b",
    re.I,
)
_LEADING_ARTICLES = {"the", "a", "an", "el", "la", "los", "las", "un", "una", "le", "les"}
_ALLOWED_EXTRA_HEAD = {
    "extended", "uncut", "unrated", "directors", "director", "cut", "remastered",
    "imax", "special", "edition", "final", "theatrical", "proper", "repack", "part", "aka",
}


def _strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _tokenize_title(text: str) -> List[str]:
    ascii_text = _strip_accents(text).lower()
    tokens = re.findall(r"[a-z0-9]+", ascii_text)
    if len(tokens) >= 2 and tokens[0] in _LEADING_ARTICLES:
        tokens = tokens[1:]
    return tokens


def strip_episode_suffix(title: str) -> str:
    """Remove trailing 'S01E05' / '1x05' appended by episode list routes."""
    cleaned = _TRAILING_EP_RE.sub("", str(title or "").strip()).strip()
    return cleaned or str(title or "").strip()


def release_matches_media(
    release_title: str,
    candidate_titles: Iterable[str],
    year: Optional[int] = None,
    season: Optional[int] = None,
    episode: Optional[int] = None,
) -> bool:
    """
    Verify that a public scraper release actually belongs to the requested movie/series
    (rejecting false-positive token matches like '12 Monkeys S01E05' or 'Krapopolis ... 12 ...'
    when searching for '12 12 12 S01E05').
    """
    if not release_title:
        return False

    norm_rel = _strip_accents(release_title)
    m = _HEAD_STOP_RE.search(norm_rel)
    head_raw = norm_rel[: m.start()] if m else norm_rel
    head_tokens = _tokenize_title(head_raw)

    # Strip trailing release year from head tokens for movies/dated shows
    rel_years = [int(t) for t in head_tokens if len(t) == 4 and t.isdigit() and 1900 <= int(t) <= 2099]
    if year and rel_years:
        # If the title itself is a 4-digit year (e.g. '1917'), only strip a *second* year token
        if str(year) in head_tokens and head_tokens != [str(year)]:
            if head_tokens[-1] == str(year):
                head_tokens = head_tokens[:-1]
        elif all(abs(ry - int(year)) > 1 for ry in rel_years):
            return False
        elif len(head_tokens) >= 2 and len(head_tokens[-1]) == 4 and head_tokens[-1].isdigit():
            head_tokens = head_tokens[:-1]
    elif len(head_tokens) >= 2 and len(head_tokens[-1]) == 4 and head_tokens[-1].isdigit():
        yr_val = int(head_tokens[-1])
        if 1920 <= yr_val <= 2099:
            head_tokens = head_tokens[:-1]

    if not head_tokens:
        return False

    title_ok = False
    for cand in candidate_titles:
        clean_cand = strip_episode_suffix(cand)
        cand_tokens = _tokenize_title(clean_cand)
        if not cand_tokens:
            continue
        if head_tokens == cand_tokens:
            title_ok = True
            break
        if len(head_tokens) > len(cand_tokens) and head_tokens[: len(cand_tokens)] == cand_tokens:
            tail = head_tokens[len(cand_tokens):]
            if all(t in _ALLOWED_EXTRA_HEAD or (len(t) == 4 and t.isdigit()) for t in tail):
                title_ok = True
                break
    if not title_ok:
        return False

    if season is not None and episode is not None:
        s_num, e_num = int(season), int(episode)
        exact_ep = re.search(
            rf"(?:\bs0*{s_num}\s*e0*{e_num}\b|\b0*{s_num}x0*{e_num}\b)",
            norm_rel,
            re.I,
        )
        if exact_ep:
            return True
        # Multi-episode range e.g. S01E01-E08 or S01E01-08
        range_match = re.search(rf"\bs0*{s_num}\s*e(\d{{1,3}})\s*-\s*e?(\d{{1,3}})\b", norm_rel, re.I)
        if range_match:
            lo, hi = int(range_match.group(1)), int(range_match.group(2))
            if lo <= e_num <= hi:
                return True
        # Full season or complete series pack
        season_pack = re.search(
            rf"(?:\bs0*{s_num}\b(?!\s*e\d)|\bseason\s*0*{s_num}\b|\btemporada\s*0*{s_num}\b|\bcomplete\b)",
            norm_rel,
            re.I,
        )
        return bool(season_pack)

    return True


class DhtSource(BaseSource):
    name = "DHT"

    def __init__(self):
        self._client = BitsearchClient()

    def is_enabled(self) -> bool:
        return True

    def search(self, item: MediaItem) -> List[StreamRelease]:
        base_title = strip_episode_suffix(item.title)
        orig_raw = (item.raw_data or {}).get("original_title") or ""
        orig_title = strip_episode_suffix(orig_raw) if orig_raw else ""
        search_title = orig_title or base_title

        candidate_titles = [t for t in (base_title, orig_title) if t]

        if item.is_episode and item.season is not None and item.episode is not None:
            query = f"{search_title} S{item.season:02d}E{item.episode:02d}"
            category = "series"
        else:
            query = f"{search_title} {item.year or ''}".strip()
            category = "movies"

        log(f"DHT searching: '{query}' ({category})", level="info")
        raw_streams = self._client.search(query, category=category)
        if not raw_streams:
            return []

        releases: List[StreamRelease] = []
        for s in raw_streams:
            try:
                from resources.lib.rtn import RTN
                meta = RTN.parse(s)

                raw_title = s.get("title") or s.get("name") or "DHT Stream"
                clean_title = raw_title.split("\n")[0].split("\r")[0].strip()
                if candidate_titles and not release_matches_media(
                    clean_title,
                    candidate_titles,
                    year=item.year,
                    season=item.season if item.is_episode else None,
                    episode=item.episode if item.is_episode else None,
                ):
                    continue

                info_hash = s.get("infoHash") or s.get("info_hash") or ""
                size = s.get("size") or 0
                try:
                    size_bytes = int(size)
                except Exception:
                    size_bytes = 0

                raw_seeds = s.get("seeders") if s.get("seeders") is not None else s.get("seeds")
                try:
                    seeds = int(raw_seeds) if raw_seeds is not None else meta.get("seeds", 0)
                except Exception:
                    seeds = 0

                if seeds <= 0:
                    continue

                source_name = s.get("source") or meta.get("addon") or "DHT"

                clean_dn = urllib.parse.quote(clean_title, safe="")
                magnet_url = f"magnet:?xt=urn:btih:{info_hash}&dn={clean_dn}" if info_hash else ""

                rel = StreamRelease(
                    source_name=source_name,
                    title=clean_title,
                    display_title=raw_title,
                    info_hash=info_hash,
                    size_bytes=size_bytes,
                    size_formatted=meta.get("size") or "",
                    seeds=seeds,
                    quality=meta.get("resolution") or "Unknown",
                    codec=meta.get("codec") or "",
                    hdr=meta.get("hdr") or "",
                    audio_channels=meta.get("audio") or "",
                    variant=meta.get("language") or "V.O.",
                    url=magnet_url,
                    extra={"raw": s},
                )
                releases.append(rel)
            except Exception as e:
                log(f"Error converting DHT stream: {e}", level="debug")

        return releases
