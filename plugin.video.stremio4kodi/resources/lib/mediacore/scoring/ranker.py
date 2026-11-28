"""
Scoring & Ranker Engine
Deduplicates releases across sources, applies RTN normalization,
and ranks streams based on user language (Castellano/Latino/VOSE), quality, and seeds.
"""

from typing import List, Dict
from resources.lib.mediacore.models import StreamRelease
from resources.lib.rtn import RTN
from resources.lib.spanish import detect_spanish, get_spanish_boost
from resources.lib.config import Config
from resources.lib.logger import log


_VARIANT_TO_ISO = {
    "CAST": "es",
    "CASTELLANO": "es",
    "LAT": "es",
    "LATINO": "es",
    "DUAL": "es",
    "VOSE": "es",
    "ES": "es",
    "ESP": "es",
    "EN": "en",
    "ENG": "en",
    "FR": "fr",
    "FRE": "fr",
    "PT": "pt",
    "POR": "pt",
    "DE": "de",
    "GER": "de",
    "IT": "it",
    "ITA": "it",
    "HI": "hi",
    "HIN": "hi",
    "ZH": "zh",
    "CHI": "zh",
}


class ScoringEngine:
    """Processes, enriches, deduplicates, and ranks stream releases."""

    def __init__(self):
        pass

    @staticmethod
    def _release_iso_langs(release: StreamRelease) -> List[str]:
        langs = []
        for entry in (release.languages or []):
            norm = _VARIANT_TO_ISO.get(str(entry).strip().upper(), str(entry).strip().lower())
            if norm and norm not in langs:
                langs.append(norm)
        if release.variant:
            v_norm = _VARIANT_TO_ISO.get(str(release.variant).strip().upper())
            if v_norm and v_norm not in langs:
                langs.append(v_norm)
        return langs

    @staticmethod
    def _language_priority_rank(release: StreamRelease, priority_langs: List[str]) -> float:
        """Return tier score so preferred languages float to the top without hiding other streams."""
        if not priority_langs:
            return 0.0
        rel_langs = ScoringEngine._release_iso_langs(release)
        v_up = str(release.variant).upper()
        total = len(priority_langs)
        for idx, iso in enumerate(priority_langs):
            if iso == "vo":
                # Original audio (V.O. / VOSE / foreign tracks not flagged as Spanish dub)
                if v_up not in ("CAST", "CASTELLANO", "LAT", "LATINO"):
                    return float((total - idx) * 10)
            elif iso in rel_langs:
                tier = float((total - idx) * 10)
                if iso == "es" and v_up == "VOSE":
                    tier -= 5.0
                return tier
        if v_up in ("MULTI", "MULTIAUDIO"):
            return 2.0
        return 0.0

    def normalize(self, release: StreamRelease):
        """Enriches release with RTN metadata if not already present."""
        raw_dict = dict(release.extra.get("raw") or {})
        if not raw_dict.get("title"):
            raw_dict["title"] = release.title
        if not raw_dict.get("name"):
            raw_dict["name"] = release.source_name
        if not raw_dict.get("seeds"):
            raw_dict["seeds"] = release.seeds
        if not raw_dict.get("size"):
            raw_dict["size"] = release.size_bytes or release.size_formatted

        meta = RTN.parse(raw_dict)

        if not release.quality or release.quality == "Unknown":
            release.quality = meta.get("resolution") or "Unknown"
        if not release.codec:
            release.codec = meta.get("codec") or ""
        if not release.hdr:
            release.hdr = meta.get("hdr") or ""
        if not release.audio_channels:
            release.audio_channels = meta.get("audio") or ""
        detected = list(meta.get("detected_langs") or [])
        if not detected and meta.get("language"):
            mapped = _VARIANT_TO_ISO.get(str(meta.get("language")).upper())
            if mapped:
                detected.append(mapped)
        if detected:
            merged = list(release.languages or [])
            for d in detected:
                if d not in merged:
                    merged.append(d)
            release.languages = merged
        elif not release.languages and meta.get("language"):
            release.languages = [meta.get("language")]
        if not release.variant or release.variant in ("Other", "VO", "V.O."):
            release.variant = meta.get("language") or release.variant or "V.O."
        if not release.size_formatted:
            release.size_formatted = meta.get("size") or ""
        if not release.seeds:
            release.seeds = meta.get("seeds") or 0
        if not release.is_debrid_cached:
            release.is_debrid_cached = meta.get("is_rd") or False
        if not release.debrid_provider:
            release.debrid_provider = meta.get("debrid_badge") or ""

        # Build colored Kodi display label
        badge = RTN.format_label(raw_dict)
        release.display_title = badge or release.title

    def deduplicate(self, releases: List[StreamRelease]) -> List[StreamRelease]:
        """
        Deduplicates releases by infoHash.
        If the same torrent is found on multiple sources (e.g. Torrentio and Jackett),
        merges them, takes max seeds, and credits all sources.
        """
        by_hash: Dict[str, StreamRelease] = {}
        unique_others: List[StreamRelease] = []

        for rel in releases:
            h = rel.info_hash
            if not h:
                unique_others.append(rel)
                continue

            if h in by_hash:
                existing = by_hash[h]
                # Merge sources
                if rel.source_name not in existing.source_name:
                    existing.source_name = f"{existing.source_name} / {rel.source_name}"
                # Max seeds
                if rel.seeds > existing.seeds:
                    existing.seeds = rel.seeds
                if rel.is_debrid_cached:
                    existing.is_debrid_cached = True
                    existing.debrid_provider = rel.debrid_provider
            else:
                by_hash[h] = rel

        return list(by_hash.values()) + unique_others

    def process_and_rank(self, releases: List[StreamRelease]) -> List[StreamRelease]:
        """Full pipeline: normalize -> deduplicate -> score & sort."""
        if not releases:
            return []

        # 1. Normalize each release with RTN
        for rel in releases:
            self.normalize(rel)

        # 2. Deduplicate
        deduped = self.deduplicate(releases)

        # 3. Calculate score for each release
        sort_by = (Config.torrent_sort() or "Seeds").lower()
        pref_quality = Config.torrent_quality() or "1080p"
        spanish_boost = Config.spanish_boost()
        filter_mode = Config.spanish_filter_mode()  # "boost", "only", "off"
        pref_variant = Config.spanish_variant()     # "all", "castellano", "latino", "dual"
        priority_langs = Config.priority_languages()

        ranked: List[StreamRelease] = []
        for rel in deduped:
            rel_langs = self._release_iso_langs(rel)
            lang_rank = self._language_priority_rank(rel, priority_langs)

            # Strict language filter only removes streams when filter_mode == "only"
            if filter_mode == "only":
                allowed_isos = set(priority_langs or ["es"])
                if not any(code in allowed_isos for code in rel_langs):
                    continue

            score = 0.0

            # Quality scoring
            q_scores = {"4K": 400, "1080p": 300, "720p": 200, "480p": 100, "Unknown": 50, "CAM": -500}
            base_q = q_scores.get(rel.quality, 50)
            score += base_q

            # Preferred quality bonus
            if rel.quality == pref_quality:
                score += 150

            # Multi-language priority bonus
            if lang_rank > 0:
                score += lang_rank * 60.0

            # Spanish variant sub-preference bonus
            v_up = str(rel.variant).upper()
            if spanish_boost and filter_mode != "off" and "es" in priority_langs:
                if v_up in ("CAST", "CASTELLANO"):
                    score += 500 if pref_variant in ("all", "castellano") else 200
                elif v_up in ("LAT", "LATINO"):
                    score += 500 if pref_variant in ("all", "latino") else 200
                elif v_up in ("DUAL",):
                    score += 450
                elif v_up == "VOSE":
                    score += 100

            # Debrid cached bonus
            if rel.is_debrid_cached:
                score += 600

            # Seeds bonus (logarithmic scaling)
            import math
            if rel.seeds > 0:
                score += math.log10(rel.seeds + 1) * 50

            rel.score = score
            rel.extra["_lang_rank"] = lang_rank
            ranked.append(rel)

        # Sort: instant streams (Debrid cached or direct HTTP URLs) prioritize configured language;
        # P2P torrents put most-seeded healthy swarms at the very top first, then language priority.
        def _is_instant(r: StreamRelease) -> int:
            if r.is_debrid_cached:
                return 1
            if not r.is_torrent and str(r.url or "").lower().startswith(("http://", "https://")):
                return 1
            return 0

        if sort_by == "quality":
            ranked.sort(
                key=lambda r: (
                    _is_instant(r),
                    1 if r.seeds > 0 else 0,
                    r.extra.get("_lang_rank", 0.0),
                    r.score,
                    r.seeds,
                ),
                reverse=True,
            )
        elif sort_by == "size":
            ranked.sort(
                key=lambda r: (
                    _is_instant(r),
                    1 if r.seeds > 0 else 0,
                    r.size_bytes,
                    r.extra.get("_lang_rank", 0.0),
                    r.seeds,
                ),
                reverse=True,
            )
        else:
            ranked.sort(
                key=lambda r: (
                    _is_instant(r),
                    r.extra.get("_lang_rank", 0.0) if _is_instant(r) else r.seeds,
                    r.seeds if _is_instant(r) else r.extra.get("_lang_rank", 0.0),
                    r.score,
                ),
                reverse=True,
            )

        log(f"ScoringEngine ranked {len(ranked)} releases (from {len(releases)} raw)", level="info")
        return ranked
