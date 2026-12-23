# -*- coding: utf-8 -*-
"""
Automatic Subtitle Search, Fetcher, Release Matcher & Bilingual Dual-SRT Builder.

Queries OpenSubtitles v3 / REST APIs for all priority languages (with release
token scoring for tighter sync) and supports merging two SRT tracks into a
bilingual Dual Subtitle file for language learning.
"""
import json
import os
import re
import urllib.parse
import urllib.request

from resources.lib.config import Config
from resources.lib.logger import log

SUBTITLE_PROVIDERS = [
    "https://opensubtitles-v3.strem.io",
    "https://opensubtitles.strem.io",
    "https://v3-cinemeta.strem.io",
]

SUBTITLE_FALLBACK_PROVIDERS = [
    "https://subhero.onrender.com",
]

LANG_META = {
    "spa": {"name": "Español (Castellano)", "flag": "[ES]", "tag": "ES"},
    "es": {"name": "Español (Castellano)", "flag": "[ES]", "tag": "ES"},
    "spl": {"name": "Español (Latino)", "flag": "[LAT]", "tag": "LAT"},
    "lat": {"name": "Español (Latino)", "flag": "[LAT]", "tag": "LAT"},
    "eng": {"name": "Inglés (English)", "flag": "[EN]", "tag": "EN"},
    "en": {"name": "Inglés (English)", "flag": "[EN]", "tag": "EN"},
    "por": {"name": "Portugués", "flag": "[PT]", "tag": "PT"},
    "pt": {"name": "Portugués", "flag": "[PT]", "tag": "PT"},
    "pob": {"name": "Portugués (Brasil)", "flag": "[BR]", "tag": "BR"},
    "pom": {"name": "Portugués (Mozambique)", "flag": "[PT]", "tag": "PT"},
    "fre": {"name": "Francés (Français)", "flag": "[FR]", "tag": "FR"},
    "fra": {"name": "Francés (Français)", "flag": "[FR]", "tag": "FR"},
    "fr": {"name": "Francés (Français)", "flag": "[FR]", "tag": "FR"},
    "ger": {"name": "Alemán (Deutsch)", "flag": "[DE]", "tag": "DE"},
    "deu": {"name": "Alemán (Deutsch)", "flag": "[DE]", "tag": "DE"},
    "de": {"name": "Alemán (Deutsch)", "flag": "[DE]", "tag": "DE"},
    "ita": {"name": "Italiano", "flag": "[IT]", "tag": "IT"},
    "it": {"name": "Italiano", "flag": "[IT]", "tag": "IT"},
    "hin": {"name": "Hindi", "flag": "[HI]", "tag": "HI"},
    "hi": {"name": "Hindi", "flag": "[HI]", "tag": "HI"},
    "chi": {"name": "Chino", "flag": "[ZH]", "tag": "ZH"},
    "zho": {"name": "Chino", "flag": "[ZH]", "tag": "ZH"},
    "zht": {"name": "Chino (Tradicional)", "flag": "[ZH]", "tag": "ZH"},
    "zhc": {"name": "Chino (Simplificado)", "flag": "[ZH]", "tag": "ZH"},
    "zh": {"name": "Chino", "flag": "[ZH]", "tag": "ZH"},
    "ara": {"name": "Árabe", "flag": "[AR]", "tag": "AR"},
    "ar": {"name": "Árabe", "flag": "[AR]", "tag": "AR"},
    "rus": {"name": "Ruso", "flag": "[RU]", "tag": "RU"},
    "ru": {"name": "Ruso", "flag": "[RU]", "tag": "RU"},
    "dan": {"name": "Danés", "flag": "[DA]", "tag": "DA"},
    "swe": {"name": "Sueco", "flag": "[SV]", "tag": "SV"},
    "nor": {"name": "Noruego", "flag": "[NO]", "tag": "NO"},
    "fin": {"name": "Finés", "flag": "[FI]", "tag": "FI"},
    "dut": {"name": "Holandés", "flag": "[NL]", "tag": "NL"},
    "nld": {"name": "Holandés", "flag": "[NL]", "tag": "NL"},
    "pol": {"name": "Polaco", "flag": "[PL]", "tag": "PL"},
    "jpn": {"name": "Japonés", "flag": "[JA]", "tag": "JA"},
    "kor": {"name": "Coreano", "flag": "[KO]", "tag": "KO"},
}

_SUB_CODE_TO_ISO1 = {
    "spa": "es", "es": "es", "spl": "es", "lat": "es",
    "eng": "en", "en": "en",
    "por": "pt", "pt": "pt", "pob": "pt", "pom": "pt",
    "fre": "fr", "fra": "fr", "fr": "fr",
    "ger": "de", "deu": "de", "de": "de",
    "ita": "it", "it": "it",
    "hin": "hi", "hi": "hi",
    "chi": "zh", "zho": "zh", "zh": "zh", "zht": "zh", "zhc": "zh", "ze": "zh",
    "ara": "ar", "ar": "ar",
    "rus": "ru", "ru": "ru",
    "jpn": "ja", "ja": "ja",
    "kor": "ko", "ko": "ko",
}

_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)


def normalize_sub_iso(code):
    """Normalize 2/3-letter or regional subtitle language code into ISO 639-1."""
    clean = (code or "").strip().lower().replace("_", "-").split("-")[0]
    return _SUB_CODE_TO_ISO1.get(clean, clean)


def _sub_temp_dir():
    try:
        import xbmcvfs
        temp_dir = xbmcvfs.translatePath("special://temp/subtitles/")
    except Exception:
        import tempfile
        temp_dir = os.path.join(tempfile.gettempdir(), "stremio_subtitles")
    os.makedirs(temp_dir, exist_ok=True)
    return temp_dir


def _release_tokens(text):
    raw = str(text or "").lower()
    return {t for t in re.split(r"[^a-z0-9]+", raw) if len(t) >= 3}


def _release_match_score(sub_item, preferred_release):
    if not preferred_release:
        return 0
    pref_tokens = _release_tokens(preferred_release)
    if not pref_tokens:
        return 0
    sub_tokens = _release_tokens(f"{sub_item.get('filename', '')} {sub_item.get('release', '')}")
    return len(pref_tokens & sub_tokens)


def _normalize_provider_url(raw_url):
    """Normalize a Stremio subtitle addon URL (strips trailing /manifest.json and slashes)."""
    url = str(raw_url or "").strip()
    if not url:
        return ""
    if not (url.startswith("http://") or url.startswith("https://")):
        return ""
    if url.lower().endswith("/manifest.json"):
        url = url[:-len("/manifest.json")]
    return url.rstrip("/")


def _collect_subtitle_providers():
    """Return deduplicated ordered list of Stremio subtitle providers (primary + fallbacks)."""
    ordered = []

    def _add(raw):
        for part in str(raw or "").split(";;"):
            norm = _normalize_provider_url(part)
            if norm and norm not in ordered:
                ordered.append(norm)

    try:
        from resources.lib import compat
        _add(compat.setting_str("subs_addon_url", ""))
    except Exception:
        pass

    for url in SUBTITLE_PROVIDERS:
        _add(url)

    try:
        from resources.lib import compat
        _add(compat.setting_str("subs_fallback_url", ""))
    except Exception:
        pass

    for url in SUBTITLE_FALLBACK_PROVIDERS:
        _add(url)

    return ordered


def fetch_subtitles_rich(
    imdb_id,
    media_type="movie",
    season=None,
    episode=None,
    timeout=6,
    preferred_release="",
    priority_langs=None,
):
    """Search OpenSubtitles + fallback Stremio subtitle addons and return rich sorted subtitle dicts."""
    if not imdb_id:
        return []

    base_imdb = imdb_id.split(":")[0] if ":" in imdb_id else imdb_id
    target_id = base_imdb
    if media_type in ("series", "tv") and season and episode:
        target_id = f"{base_imdb}:{season}:{episode}"
    elif ":" in imdb_id:
        target_id = imdb_id

    if priority_langs is None:
        try:
            prio = list(Config.priority_languages() or ["es"])
        except Exception:
            prio = ["es", "en"]
    else:
        prio = [normalize_sub_iso(c) for c in priority_langs if c]
    if "en" not in prio:
        prio.append("en")
    primary_iso = next((c for c in prio if c and c != "vo"), "es")

    providers = _collect_subtitle_providers()

    results = []
    seen_urls = set()

    for base_url in providers:
        try:
            endpoint = f"{base_url}/subtitles/{media_type}/{target_id}.json"
            req = urllib.request.Request(
                endpoint,
                headers={
                    "User-Agent": "Stremio4Kodi/4.6",
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace"))
            subs = data.get("subtitles", [])

            added_here = 0
            for s in subs:
                url = s.get("url", "")
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)

                lang_code = s.get("lang", "").lower()
                iso1 = normalize_sub_iso(lang_code)
                meta = LANG_META.get(lang_code, {
                    "name": lang_code.upper() if lang_code else "Desconocido",
                    "flag": f"[{iso1.upper() or lang_code.upper()}]" if (iso1 or lang_code) else "[SUB]",
                    "tag": (iso1 or lang_code).upper(),
                })

                filename = s.get("subtitleFileName") or s.get("movieReleaseName") or f"{lang_code}_{s.get('id', 'sub')}.srt"
                release = s.get("movieReleaseName") or s.get("releaseGroup") or ""
                fmt = s.get("releaseFormat") or ("SRT" if filename.lower().endswith(".srt") else "")
                fps_milli = s.get("fpsMilli")
                fps = round(fps_milli / 1000.0, 3) if fps_milli else None

                results.append({
                    "id": str(s.get("id", len(results))),
                    "lang": lang_code,
                    "iso1": iso1,
                    "lang_name": meta["name"],
                    "flag": meta["flag"],
                    "tag": meta["tag"],
                    "filename": filename,
                    "release": release,
                    "format": fmt,
                    "fps": fps,
                    "url": url,
                })
                added_here += 1

            if added_here:
                log(f"Fetched {added_here} subtitles from {base_url}", level="info")
                has_primary = any(
                    (r.get("iso1") or normalize_sub_iso(r.get("lang"))) == primary_iso
                    for r in results
                )
                if has_primary:
                    break
        except Exception as e:
            log(f"Subtitle provider fetch error from {base_url}: {e}", level="debug")

    def _sort_key(item):
        iso = item.get("iso1") or normalize_sub_iso(item.get("lang"))
        lang_idx = prio.index(iso) if iso in prio else len(prio) + 1
        rel_overlap = _release_match_score(item, preferred_release)
        return (lang_idx, -rel_overlap)

    results.sort(key=_sort_key)
    return results


def fetch_subtitles(imdb_id, media_type="movie", season=None, episode=None, timeout=5):
    """Backwards-compatible wrapper returning a list of URLs (Spanish + English)."""
    rich = fetch_subtitles_rich(imdb_id, media_type, season, episode, timeout=timeout)
    return [r["url"] for r in rich if r.get("iso1") in ("es", "en")]


# Alias for backwards compatibility
fetch_spanish_subtitles = fetch_subtitles


_VTT_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})[^\n]*"
)


def vtt_to_srt(vtt_text):
    """Convert WebVTT (.vtt) text to standard SubRip (.srt) text."""
    if not vtt_text:
        return ""
    text = str(vtt_text).lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", text.strip())
    cues = []
    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        first_up = lines[0].upper()
        if first_up.startswith("WEBVTT") or first_up.startswith("NOTE") or first_up.startswith("STYLE"):
            continue
        ts_idx = None
        match = None
        for idx, line in enumerate(lines[:2]):
            m = _VTT_TIME_RE.match(line)
            if m:
                ts_idx = idx
                match = m
                break
        if match is None:
            continue
        sh, sm, ss, sms, eh, em, es, ems = match.groups()
        start_ts = f"{int(sh or 0):02d}:{sm}:{ss},{sms}"
        end_ts = f"{int(eh or 0):02d}:{em}:{es},{ems}"
        body = "\n".join(lines[ts_idx + 1:]).strip()
        if body:
            cues.append(f"{len(cues) + 1}\n{start_ts} --> {end_ts}\n{body}")
    return ("\n\n".join(cues) + "\n") if cues else ""


def download_subtitle_file(url, filename=None):
    """Download a subtitle file (auto-converting WebVTT to SRT) and save it under Kodi temp/subtitles/."""
    temp_dir = _sub_temp_dir()

    if not filename:
        filename = "subtitle.srt"
    else:
        filename = re.sub(r'[\\/*?:"<>|]', "", filename)
        if not filename.lower().endswith(".srt"):
            filename += ".srt"

    local_path = os.path.join(temp_dir, filename)

    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "plugin.video.stremio4kodi",
                "Accept": "*/*",
            },
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            content = resp.read(2 * 1024 * 1024)

        head = content[:64].lstrip(b"\xef\xbb\xbf \t\r\n")
        if head.startswith(b"WEBVTT"):
            converted = vtt_to_srt(content.decode("utf-8", errors="replace"))
            if converted:
                content = converted.encode("utf-8")

        with open(local_path, "wb") as f:
            f.write(content)

        log(f"Subtitle downloaded to {local_path} ({len(content)} bytes)", level="info")
        return local_path
    except Exception as e:
        log(f"Error downloading subtitle: {type(e).__name__}", level="error")
        return None


def _to_ms(h, m, s, ms):
    ms_pad = str(ms).ljust(3, "0")[:3]
    return ((int(h) * 3600) + (int(m) * 60) + int(s)) * 1000 + int(ms_pad)


def format_srt_timestamp(ms):
    """Format milliseconds as SRT timestamp ``HH:MM:SS,mmm``."""
    total_ms = max(0, int(ms))
    rem, millis = divmod(total_ms, 1000)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def parse_srt_cues(srt_text):
    """Parse raw SRT text into chronologically sorted ``[(start_ms, end_ms, clean_text)]``."""
    if not srt_text:
        return []
    text = str(srt_text).lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", text.strip())
    cues = []
    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = 0
        m = _SRT_TIME_RE.search(lines[0])
        if not m and len(lines) >= 2:
            ts_idx = 1
            m = _SRT_TIME_RE.search(lines[1])
        if not m:
            continue
        start_ms = _to_ms(*m.groups()[:4])
        end_ms = _to_ms(*m.groups()[4:])
        body_lines = lines[ts_idx + 1:]
        if not body_lines:
            continue
        body = "\n".join(body_lines).strip()
        if body:
            cues.append((start_ms, max(start_ms + 200, end_ms), body))
    cues.sort(key=lambda c: c[0])
    return cues


_FPS_ALIGNMENT_SCALES = (
    1.0,
    23.976 / 25.0,   # PAL 25fps -> NTSC 23.976fps
    25.0 / 23.976,   # NTSC 23.976fps -> PAL 25fps
    23.976 / 24.0,   # 24fps -> 23.976fps
    24.0 / 23.976,   # 23.976fps -> 24fps
)


def _score_alignment(primary_cues, ref_cues, scale=1.0, offset_ms=0.0, tolerance_ms=350):
    """Fast O(N+M) sweep measuring what fraction of ref_cues align with transformed primary_cues."""
    if not primary_cues or not ref_cues:
        return 0.0, 0
    matched = 0
    p_idx = 0
    num_p = len(primary_cues)
    for r_start, r_end, _ in ref_cues:
        while p_idx < num_p and (primary_cues[p_idx][1] * scale + offset_ms) < (r_start - tolerance_ms):
            p_idx += 1
        scan = p_idx
        found = False
        while scan < num_p:
            p_start = primary_cues[scan][0] * scale + offset_ms
            p_end = primary_cues[scan][1] * scale + offset_ms
            if p_start > r_end + tolerance_ms:
                break
            overlap = min(r_end, p_end) - max(r_start, p_start)
            if overlap > 0 or abs(p_start - r_start) <= tolerance_ms:
                found = True
                break
            scan += 1
        if found:
            matched += 1
    return matched / float(len(ref_cues)), matched


def _sample_evenly(items, limit=120):
    if len(items) <= limit:
        return items
    step = len(items) / float(limit)
    return [items[int(i * step)] for i in range(limit)]


def estimate_cue_alignment(primary_cues, ref_cues, max_offset_ms=120000):
    """
    Estimate best (scale, offset_ms, best_ratio, raw_ratio) to align primary_cues to ref_cues.
    Handles constant intro/recap offsets and PAL/NTSC FPS drift (25 <-> 23.976).
    """
    if len(primary_cues) < 5 or len(ref_cues) < 5:
        raw_ratio, _ = _score_alignment(primary_cues, ref_cues, 1.0, 0.0)
        return 1.0, 0.0, raw_ratio, raw_ratio

    raw_ratio, _ = _score_alignment(primary_cues, ref_cues, 1.0, 0.0)
    if raw_ratio >= 0.72:
        return 1.0, 0.0, raw_ratio, raw_ratio

    p_sample = _sample_evenly(primary_cues, 120)
    r_sample = _sample_evenly(ref_cues, 120)

    best_scale = 1.0
    best_offset = 0.0
    best_ratio = raw_ratio
    bucket_ms = 500

    for scale in _FPS_ALIGNMENT_SCALES:
        hist = {}
        for r_start, _, _ in r_sample:
            for p_start, _, _ in p_sample:
                dt = r_start - (p_start * scale)
                if -max_offset_ms <= dt <= max_offset_ms:
                    b = int(round(dt / bucket_ms))
                    hist[b] = hist.get(b, 0) + 1
        if not hist:
            continue

        top_buckets = sorted(hist.items(), key=lambda kv: kv[1], reverse=True)[:3]
        candidate_offsets = [b * bucket_ms for b, _ in top_buckets]
        if scale == 1.0 and 0 not in candidate_offsets:
            candidate_offsets.append(0)

        for approx_off in candidate_offsets:
            # Refine offset using median of pairwise diffs near the histogram peak
            near = []
            for r_start, _, _ in r_sample:
                for p_start, _, _ in p_sample:
                    dt = r_start - (p_start * scale)
                    if abs(dt - approx_off) <= 750:
                        near.append(dt)
            if near:
                near.sort()
                refined_off = near[len(near) // 2]
            else:
                refined_off = float(approx_off)

            ratio, _ = _score_alignment(primary_cues, ref_cues, scale, refined_off)
            if ratio > best_ratio + 0.005:
                best_ratio = ratio
                best_scale = scale
                best_offset = refined_off

    # Fine-tune best offset in +/- 200ms steps
    if best_ratio > raw_ratio:
        base_off = best_offset
        for delta in (-400, -200, 200, 400):
            cand_off = base_off + delta
            ratio, _ = _score_alignment(primary_cues, ref_cues, best_scale, cand_off)
            if ratio > best_ratio + 0.002:
                best_ratio = ratio
                best_offset = cand_off

    if best_ratio >= raw_ratio + 0.12 and best_ratio >= 0.25:
        return best_scale, best_offset, best_ratio, raw_ratio
    return 1.0, 0.0, raw_ratio, raw_ratio


def align_cues_to_reference(primary_cues, ref_cues):
    """Return time-aligned copy of primary_cues (or original if already synced / no clear gain)."""
    scale, offset_ms, best_ratio, raw_ratio = estimate_cue_alignment(primary_cues, ref_cues)
    if scale == 1.0 and offset_ms == 0.0:
        return primary_cues, (1.0, 0.0, raw_ratio, raw_ratio)

    aligned = []
    for p_start, p_end, p_text in primary_cues:
        new_start = max(0, int(round(p_start * scale + offset_ms)))
        new_end = max(new_start + 200, int(round(p_end * scale + offset_ms)))
        aligned.append((new_start, new_end, p_text))
    aligned.sort(key=lambda c: c[0])
    log(
        f"Dual subtitle auto-aligned: scale={scale:.5f}, offset={offset_ms:+.0f}ms "
        f"(match {raw_ratio * 100:.0f}% -> {best_ratio * 100:.0f}%)",
        level="info",
    )
    return aligned, (scale, offset_ms, best_ratio, raw_ratio)


def merge_dual_srt(primary_srt_text, learning_srt_text, tolerance_ms=120, auto_align=True):
    """Merge native (top grey) and learning (bottom bright) SRT tracks cleanly cue-by-cue."""
    primary_cues = parse_srt_cues(primary_srt_text)
    learning_cues = parse_srt_cues(learning_srt_text)
    if not primary_cues and not learning_cues:
        return ""
    if not learning_cues:
        return primary_srt_text or ""
    if not primary_cues:
        return learning_srt_text or ""

    effective_tol = tolerance_ms
    if auto_align:
        primary_cues, (scale, offset_ms, _best_r, _raw_r) = align_cues_to_reference(primary_cues, learning_cues)
        if scale != 1.0 or offset_ms != 0.0:
            effective_tol = max(tolerance_ms, 280)

    # Assign each primary cue to its single best-overlapping learning cue (prevents cross-scene bleed)
    learning_matches = {i: [] for i in range(len(learning_cues))}
    used_primary = set()
    l_idx = 0
    num_l = len(learning_cues)

    for p_i, (p_start, p_end, p_text) in enumerate(primary_cues):
        while l_idx < num_l and learning_cues[l_idx][1] < p_start - effective_tol:
            l_idx += 1

        best_l = None
        best_score = -1
        scan = l_idx
        while scan < num_l and learning_cues[scan][0] <= p_end + effective_tol:
            l_start, l_end, _ = learning_cues[scan]
            overlap = min(l_end, p_end) - max(l_start, p_start)
            start_diff = abs(p_start - l_start)
            if overlap > 0 or start_diff <= effective_tol:
                score = overlap if overlap > 0 else (effective_tol - start_diff)
                if score > best_score:
                    best_score = score
                    best_l = scan
            scan += 1

        if best_l is not None:
            learning_matches[best_l].append(p_text)
            used_primary.add(p_i)

    merged = []
    for l_i, (l_start, l_end, l_text) in enumerate(learning_cues):
        matched_texts = learning_matches[l_i]
        if matched_texts:
            p_joined = " ".join(t.replace("\n", " ") for t in matched_texts[:2]).strip()
            combined = f'<font color="#B0BEC5">{p_joined}</font>\n{l_text}'
        else:
            combined = l_text
        merged.append((l_start, l_end, combined))

    # Preserve unmatched native-language cues so no dialogue is omitted
    for idx, (p_start, p_end, p_text) in enumerate(primary_cues):
        if idx not in used_primary:
            merged.append((p_start, p_end, f'<font color="#B0BEC5">{p_text}</font>'))

    merged.sort(key=lambda c: (c[0], c[1]))
    out = []
    for num, (start_ms, end_ms, body) in enumerate(merged, 1):
        out.append(f"{num}\n{format_srt_timestamp(start_ms)} --> {format_srt_timestamp(end_ms)}\n{body}")
    return "\n\n".join(out) + "\n"


def _read_srt_text(path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return ""


def build_dual_subtitle_file(primary_path, learning_path, output_name="Dual - Bilingual.srt"):
    """Build and write a merged Dual SRT file on disk, returning its path or None."""
    if not primary_path or not learning_path:
        return None
    if not (os.path.exists(primary_path) and os.path.exists(learning_path)):
        return None

    p_text = _read_srt_text(primary_path)
    l_text = _read_srt_text(learning_path)
    merged = merge_dual_srt(p_text, l_text)
    if not merged:
        return None

    safe_name = re.sub(r'[\\/*?:"<>|]', "", output_name or "Dual.srt")
    if not safe_name.lower().endswith(".srt"):
        safe_name += ".srt"
    out_path = os.path.join(_sub_temp_dir(), safe_name)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(merged)
    return out_path


def apply_subtitle_to_player(local_path):
    """Inject and enable a local subtitle file into the active Kodi Player."""
    try:
        import xbmc
        player = xbmc.Player()
        if player.isPlaying():
            player.setSubtitles(local_path)
            player.showSubtitles(True)
            log(f"Subtitle injected to active player: {local_path}", level="info")
            return True
        return False
    except Exception as e:
        log(f"Error injecting subtitle to player: {e}", level="error")
        return False


def _pick_best_aligned_candidate(candidate_paths, reference_path):
    """Choose the native subtitle file that best aligns temporally with the reference track."""
    if not candidate_paths:
        return None
    if len(candidate_paths) == 1 or not reference_path or not os.path.exists(reference_path):
        return candidate_paths[0]

    ref_cues = parse_srt_cues(_read_srt_text(reference_path))
    if len(ref_cues) < 5:
        return candidate_paths[0]

    best_path = candidate_paths[0]
    best_score = -1.0
    for path in candidate_paths:
        cues = parse_srt_cues(_read_srt_text(path))
        if not cues:
            continue
        _scale, _off, aligned_ratio, raw_ratio = estimate_cue_alignment(cues, ref_cues)
        # Prefer naturally synced tracks (raw_ratio bonus), then highest aligned match ratio
        score = aligned_ratio + (0.20 * raw_ratio)
        if score > best_score:
            best_score = score
            best_path = path
    return best_path


def prepare_subtitles_for_playback(
    imdb_id,
    media_type="movie",
    season=None,
    episode=None,
    max_per_lang=1,
    preferred_release="",
    langs=None,
    dual_enabled=None,
    learning_lang=None,
    native_lang=None,
):
    """Fetch and download subtitles for configured native + learning + priority languages."""
    from resources.lib.fanout import collect_bounded

    native_iso = normalize_sub_iso(native_lang if native_lang is not None else Config.subs_language()) or "es"
    dual_on = Config.subs_dual_enabled() if dual_enabled is None else bool(dual_enabled)
    learn_iso = normalize_sub_iso(learning_lang if learning_lang is not None else Config.subs_learning_lang())

    target_langs = [native_iso]
    if dual_on and learn_iso and learn_iso not in target_langs:
        target_langs.append(learn_iso)

    extra_langs = langs if langs is not None else Config.priority_languages()
    for code in extra_langs:
        if code == "vo":
            continue
        iso = normalize_sub_iso(code)
        if iso and iso not in target_langs:
            target_langs.append(iso)

    rich_subs = fetch_subtitles_rich(
        imdb_id,
        media_type,
        season,
        episode,
        timeout=3.5,
        preferred_release=preferred_release,
        priority_langs=target_langs,
    )
    if not rich_subs:
        return []

    selected = []
    for iso in target_langs:
        matches = [s for s in rich_subs if (s.get("iso1") or normalize_sub_iso(s.get("lang"))) == iso]
        # In Dual mode, fetch up to 3 native-language candidates so we can pick the one best synced to V.O.
        take = max(max_per_lang, 3) if (dual_on and learn_iso and learn_iso != native_iso and iso == native_iso) else max_per_lang
        selected.extend(matches[:take])

    if not selected:
        return []

    def _worker(idx_and_sub):
        idx, s = idx_and_sub
        fn = s.get("filename", "")
        clean_fn = re.sub(r"\.srt$", "", fn, flags=re.I)
        clean_fn = re.sub(r"[^\w\.\-\s]", "", clean_fn).strip()[:45]
        lang = s.get("iso1") or s.get("lang") or "sub"
        lang_name = s.get("lang_name", "Subtitulo")
        suffix = f"_{idx}" if idx > 0 else ""
        target_name = f"{lang_name} - {clean_fn}{suffix}.{lang}.srt"
        path = download_subtitle_file(s.get("url"), target_name)
        return (lang, path)

    downloaded_paths = []
    by_iso_list = {}
    try:
        results = collect_bounded(
            _worker,
            list(enumerate(selected)),
            max_workers=min(4, len(selected)),
            on_error=lambda _s, exc: log(f"Subtitle worker error: {exc}", level="debug"),
        )
        for iso, p in results:
            if p and os.path.exists(p):
                by_iso_list.setdefault(iso, []).append(p)
                if len(by_iso_list[iso]) <= max_per_lang:
                    downloaded_paths.append(p)
    except Exception as e:
        log(f"Error in prepare_subtitles_for_playback: {e}", level="debug")

    if dual_on and learn_iso and learn_iso != native_iso:
        native_candidates = by_iso_list.get(native_iso) or []
        learn_candidates = by_iso_list.get(learn_iso) or []
        if native_candidates and learn_candidates:
            best_native = _pick_best_aligned_candidate(native_candidates, learn_candidates[0])
            if best_native and best_native not in downloaded_paths:
                downloaded_paths.insert(0, best_native)
            dual_name = f"Dual [Gris {native_iso.upper()} - Abajo {learn_iso.upper()}] - {imdb_id.split(':')[0]}.srt"
            dual_path = build_dual_subtitle_file(best_native, learn_candidates[0], output_name=dual_name)
            if dual_path:
                downloaded_paths.insert(0, dual_path)

    return downloaded_paths
