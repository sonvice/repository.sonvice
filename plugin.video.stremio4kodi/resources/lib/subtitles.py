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


def merge_dual_srt(primary_srt_text, learning_srt_text, tolerance_ms=120):
    """Merge native (top grey) and learning (bottom bright) SRT tracks cleanly cue-by-cue."""
    primary_cues = parse_srt_cues(primary_srt_text)
    learning_cues = parse_srt_cues(learning_srt_text)
    if not primary_cues and not learning_cues:
        return ""
    if not learning_cues:
        return primary_srt_text or ""
    if not primary_cues:
        return learning_srt_text or ""

    used_primary = set()
    merged = []

    p_idx = 0
    num_p = len(primary_cues)
    for l_start, l_end, l_text in learning_cues:
        while p_idx < num_p and primary_cues[p_idx][1] < l_start - tolerance_ms:
            p_idx += 1

        matched = []
        scan = p_idx
        while scan < num_p and primary_cues[scan][0] <= l_end + tolerance_ms:
            p_start, p_end, p_text = primary_cues[scan]
            overlap = min(l_end, p_end) - max(l_start, p_start)
            # Accept real overlap or tight boundary match (<= tolerance_ms), cap to 2 lines to avoid clutter
            if overlap > 0 or (abs(p_start - l_start) <= tolerance_ms):
                matched.append((scan, p_text))
            scan += 1

        if matched:
            for m_idx, _ in matched:
                used_primary.add(m_idx)
            p_joined = " ".join(t.replace("\n", " ") for _, t in matched[:2]).strip()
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
        selected.extend(matches[:max_per_lang])

    if not selected:
        return []

    def _worker(s):
        fn = s.get("filename", "")
        clean_fn = re.sub(r"\.srt$", "", fn, flags=re.I)
        clean_fn = re.sub(r"[^\w\.\-\s]", "", clean_fn).strip()[:45]
        lang = s.get("iso1") or s.get("lang") or "sub"
        lang_name = s.get("lang_name", "Subtitulo")
        target_name = f"{lang_name} - {clean_fn}.{lang}.srt"
        path = download_subtitle_file(s.get("url"), target_name)
        return (lang, path)

    downloaded_paths = []
    by_iso = {}
    try:
        results = collect_bounded(
            _worker,
            selected,
            max_workers=min(4, len(selected)),
            on_error=lambda _s, exc: log(f"Subtitle worker error: {exc}", level="debug"),
        )
        for iso, p in results:
            if p and os.path.exists(p):
                downloaded_paths.append(p)
                if iso not in by_iso:
                    by_iso[iso] = p
    except Exception as e:
        log(f"Error in prepare_subtitles_for_playback: {e}", level="debug")

    if dual_on and learn_iso and learn_iso != native_iso:
        if native_iso in by_iso and learn_iso in by_iso:
            dual_name = f"Dual [Gris {native_iso.upper()} - Abajo {learn_iso.upper()}] - {imdb_id.split(':')[0]}.srt"
            dual_path = build_dual_subtitle_file(by_iso[native_iso], by_iso[learn_iso], output_name=dual_name)
            if dual_path:
                downloaded_paths.insert(0, dual_path)

    return downloaded_paths
