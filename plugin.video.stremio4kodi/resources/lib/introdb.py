# -*- coding: utf-8 -*-
"""
TheIntroDB / IntroDB Client — Community intro & recap timestamps for TV episodes.

Pure Python (zero xbmc* imports) with CacheDB persistence, strict TLS,
bounded timeouts, and support for both TheIntroDB v4 (milliseconds) and
IntroDB legacy/segments (seconds) JSON schemas.
"""
import json
import urllib.parse
import urllib.request

from resources.lib.logger import log

THEINTRODB_V4_URL = "https://api.theintrodb.org/v4/media"
INTRODB_SEGMENTS_URL = "https://api.introdb.app/segments"

USER_AGENT = "Stremio4Kodi/4.6"
MIN_SEGMENT_DURATION_SEC = 3.0
MAX_RESPONSE_BYTES = 256 * 1024
CACHE_TTL_HIT = 24 * 3600
CACHE_TTL_MISS = 6 * 3600


def _coerce_seconds(entry):
    """Extract a valid (start_sec, end_sec) tuple from a single segment dict."""
    if not isinstance(entry, dict):
        return None

    start = None
    end = None
    if "start_ms" in entry and "end_ms" in entry:
        try:
            start = float(entry["start_ms"]) / 1000.0
            end = float(entry["end_ms"]) / 1000.0
        except (TypeError, ValueError):
            return None
    elif "start_sec" in entry and "end_sec" in entry:
        try:
            start = float(entry["start_sec"])
            end = float(entry["end_sec"])
        except (TypeError, ValueError):
            return None
    elif "start" in entry and "end" in entry:
        try:
            start = float(entry["start"])
            end = float(entry["end"])
        except (TypeError, ValueError):
            return None

    if start is None or end is None:
        return None
    if start < 0 or end <= start or (end - start) < MIN_SEGMENT_DURATION_SEC:
        return None
    return (round(start, 2), round(end, 2))


def parse_segments_payload(payload):
    """
    Normalize TheIntroDB v4 or IntroDB segments JSON into:
        {"intro": (start_sec, end_sec), "recap": (start_sec, end_sec), ...}
    """
    if not isinstance(payload, dict):
        return {}

    segments = {}
    for seg_type in ("intro", "recap", "credits", "preview"):
        raw = payload.get(seg_type)
        if not raw:
            continue
        if isinstance(raw, list):
            for item in raw:
                parsed = _coerce_seconds(item)
                if parsed:
                    segments[seg_type] = parsed
                    break
        elif isinstance(raw, dict):
            parsed = _coerce_seconds(raw)
            if parsed:
                segments[seg_type] = parsed
    return segments


def _http_get_json(url, timeout=3.0):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else None


def fetch_episode_segments(
    imdb_id="",
    season=0,
    episode=0,
    tmdb_id="",
    cache=None,
    timeout=3.0,
    http_get_fn=None,
):
    """
    Fetch intro/recap timestamps for a TV episode from TheIntroDB with IntroDB fallback.
    Returns a dict like ``{"intro": (12.0, 75.0), "recap": (1.0, 11.0)}`` or ``{}``.
    """
    clean_imdb = str(imdb_id or "").strip().split(":")[0]
    clean_tmdb = str(tmdb_id or "").strip()
    try:
        s_num = int(season or 0)
        e_num = int(episode or 0)
    except (TypeError, ValueError):
        return {}

    if s_num <= 0 or e_num <= 0 or (not clean_imdb and not clean_tmdb):
        return {}

    cache_key = f"introdb:{clean_imdb or clean_tmdb}:s{s_num}e{e_num}"
    if cache is not None:
        try:
            cached = cache.get(cache_key)
            if isinstance(cached, dict):
                return {
                    k: (float(v[0]), float(v[1]))
                    for k, v in cached.items()
                    if isinstance(v, (list, tuple)) and len(v) == 2
                }
        except Exception:
            pass

    fetcher = http_get_fn or _http_get_json
    candidates = []

    if clean_imdb:
        qs_v4 = urllib.parse.urlencode({"imdb_id": clean_imdb, "season": s_num, "episode": e_num})
        candidates.append(f"{THEINTRODB_V4_URL}?{qs_v4}")
    elif clean_tmdb:
        qs_v4 = urllib.parse.urlencode({"tmdb_id": clean_tmdb, "season": s_num, "episode": e_num})
        candidates.append(f"{THEINTRODB_V4_URL}?{qs_v4}")

    if clean_imdb:
        qs_legacy = urllib.parse.urlencode({"imdb_id": clean_imdb, "season": s_num, "episode": e_num})
        candidates.append(f"{INTRODB_SEGMENTS_URL}?{qs_legacy}")

    segments = {}
    for url in candidates:
        try:
            payload = fetcher(url, timeout=timeout)
            parsed = parse_segments_payload(payload)
            if parsed:
                segments = parsed
                log(
                    f"IntroDB segments loaded for {clean_imdb or clean_tmdb} S{s_num:02d}E{e_num:02d}: "
                    f"{list(segments.keys())}",
                    level="info",
                )
                break
        except Exception as exc:
            log(f"IntroDB lookup notice ({url.split('?')[0]}): {type(exc).__name__}", level="debug")

    if cache is not None:
        try:
            serializable = {k: [v[0], v[1]] for k, v in segments.items()}
            cache.set(cache_key, serializable, ttl=CACHE_TTL_HIT if segments else CACHE_TTL_MISS)
        except Exception:
            pass

    return segments


def find_active_segment(segments, current_sec, skipped_types=None, allow_recap=True):
    """
    Return ``(seg_type, start_sec, end_sec)`` if ``current_sec`` is inside an unskipped
    intro or recap segment (with at least 2s left before end), else ``None``.
    """
    if not segments or current_sec is None:
        return None
    try:
        pos = float(current_sec)
    except (TypeError, ValueError):
        return None

    skipped = skipped_types or set()
    order = ("recap", "intro") if allow_recap else ("intro",)
    for seg_type in order:
        if seg_type in skipped:
            continue
        bounds = segments.get(seg_type)
        if not bounds or len(bounds) != 2:
            continue
        start_sec, end_sec = float(bounds[0]), float(bounds[1])
        if start_sec <= pos < (end_sec - 2.0):
            return (seg_type, start_sec, end_sec)
    return None
