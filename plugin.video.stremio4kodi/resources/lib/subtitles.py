# -*- coding: utf-8 -*-
"""
Robust Subtitle Search, Fetcher & Release Matcher.

Queries OpenSubtitles v3 (zero-config Stremio endpoints) with automatic fallback
to multi-source Stremio subtitle providers (e.g. SubHero) when the preferred
language is missing, scores candidates by release token overlap, and converts
WebVTT (.vtt) responses to standard SubRip (.srt) automatically.
"""
import hashlib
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

_VTT_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})[^\n]*"
)

_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")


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
            sub_lang = normalize_sub_iso(Config.subs_language()) or "es"
            prio = [sub_lang]
            for code in Config.priority_languages() or []:
                iso = normalize_sub_iso(code)
                if iso and iso != "vo" and iso not in prio:
                    prio.append(iso)
        except Exception:
            prio = ["es", "en"]
    else:
        prio = [normalize_sub_iso(c) for c in priority_langs if c and c != "vo"]
    if "en" not in prio:
        prio.append("en")
    primary_iso = prio[0] if prio else "es"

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


fetch_spanish_subtitles = fetch_subtitles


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
    """Parse raw SRT text into chronologically sorted ``[(start_ms, end_ms, body)]``."""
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
        body = "\n".join(lines[ts_idx + 1:]).strip()
        if body:
            cues.append((start_ms, max(start_ms + 200, end_ms), body))
    cues.sort(key=lambda c: c[0])
    return cues


def _read_srt_text(path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return ""


def _translate_text_batch(lines, target_lang="es", source_lang="en", timeout=6.0):
    """
    Translate a list of single-line cue texts 1:1 using the public Google Translate GTX endpoint.
    Returns a list of translated strings with the exact same length as ``lines`` (empty string on miss).
    """
    if not lines:
        return []
    cleaned = [re.sub(r"\s+", " ", _HTML_TAG_RE.sub("", ln or "")).strip() for ln in lines]
    joined = "\n".join(cleaned)
    if not joined.strip():
        return [""] * len(lines)

    params = urllib.parse.urlencode({
        "client": "gtx",
        "sl": source_lang or "auto",
        "tl": target_lang or "es",
        "dt": "t",
    })
    url = f"https://translate.googleapis.com/translate_a/single?{params}"
    body = urllib.parse.urlencode({"q": joined}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read(1024 * 1024).decode("utf-8", errors="replace"))

    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        return [""] * len(lines)

    full_translated = "".join(
        str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]
    )
    out_lines = [ln.strip() for ln in full_translated.replace("\r\n", "\n").split("\n")]
    if len(out_lines) == len(lines):
        return out_lines

    # Fallback: pad/truncate safely only if line count matches closely; otherwise return empty to avoid misalignment
    if abs(len(out_lines) - len(lines)) <= 1 and len(lines) > 2:
        if len(out_lines) < len(lines):
            out_lines.extend([""] * (len(lines) - len(out_lines)))
        return out_lines[:len(lines)]
    return [""] * len(lines)


def build_translated_dual_srt(
    source_srt_text,
    target_lang="es",
    source_lang="en",
    translate_batch_fn=None,
    batch_size=28,
    max_chars_per_batch=2600,
):
    """
    Create a 100% synced 1:1 Dual SRT by translating each cue of ``source_srt_text``
    while keeping the exact original timestamps (0 ms desync).
    """
    cues = parse_srt_cues(source_srt_text)
    if not cues:
        return ""

    translator = translate_batch_fn or _translate_text_batch

    # Chunk cues into bounded character batches
    batches = []
    cur_indices = []
    cur_texts = []
    cur_chars = 0
    for idx, (_s, _e, body) in enumerate(cues):
        flat = re.sub(r"\s+", " ", _HTML_TAG_RE.sub("", body)).strip()
        if cur_texts and (len(cur_texts) >= batch_size or cur_chars + len(flat) > max_chars_per_batch):
            batches.append((cur_indices, cur_texts))
            cur_indices = []
            cur_texts = []
            cur_chars = 0
        cur_indices.append(idx)
        cur_texts.append(flat)
        cur_chars += len(flat) + 1
    if cur_texts:
        batches.append((cur_indices, cur_texts))

    translations = [""] * len(cues)

    def _run_batch(item):
        indices, texts = item
        try:
            res = translator(texts, target_lang=target_lang, source_lang=source_lang)
            return indices, res
        except Exception as exc:
            log(f"Dual 1:1 subtitle batch translate notice: {type(exc).__name__}", level="debug")
            return indices, [""] * len(texts)

    from resources.lib.fanout import collect_bounded

    results = collect_bounded(_run_batch, batches, max_workers=min(4, max(1, len(batches))))
    translated_count = 0
    for indices, trans_list in results:
        if not isinstance(trans_list, (list, tuple)):
            continue
        for idx, tr in zip(indices, trans_list):
            tr_clean = str(tr or "").strip()
            if tr_clean:
                translations[idx] = tr_clean
                translated_count += 1

    if translated_count == 0:
        return ""

    out_blocks = []
    for num, ((start_ms, end_ms, orig_body), tr_text) in enumerate(zip(cues, translations), 1):
        orig_flat = re.sub(r"\s+", " ", _HTML_TAG_RE.sub("", orig_body)).strip()
        if tr_text and tr_text.lower() != orig_flat.lower():
            combined = f'<font color="#B0BEC5">{tr_text}</font>\n{orig_body}'
        else:
            combined = orig_body
        out_blocks.append(f"{num}\n{format_srt_timestamp(start_ms)} --> {format_srt_timestamp(end_ms)}\n{combined}")
    return "\n\n".join(out_blocks) + "\n"


def build_translated_dual_srt_file(
    source_path,
    target_lang="es",
    source_lang="en",
    output_name=None,
    translate_batch_fn=None,
):
    """Build (or reuse cached) 1:1 translated Dual SRT file on disk from ``source_path``."""
    if not source_path or not os.path.exists(source_path):
        return None
    raw = _read_srt_text(source_path)
    if not raw.strip():
        return None

    sig = hashlib.sha1(f"{target_lang}:{raw}".encode("utf-8", errors="ignore")).hexdigest()[:12]
    safe_name = re.sub(
        r'[\\/*?:"<>|]',
        "",
        output_name or f"Dual 1-1 [{target_lang.upper()} + {source_lang.upper()}] - {sig}.srt",
    )
    if not safe_name.lower().endswith(".srt"):
        safe_name += ".srt"
    out_path = os.path.join(_sub_temp_dir(), safe_name)

    if os.path.exists(out_path) and os.path.getsize(out_path) > 32:
        log(f"Reusing cached 1:1 Dual SRT: {out_path}", level="info")
        return out_path

    merged = build_translated_dual_srt(
        raw,
        target_lang=target_lang,
        source_lang=source_lang,
        translate_batch_fn=translate_batch_fn,
    )
    if not merged:
        return None

    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(merged)
    log(f"Built 1:1 translated Dual SRT: {out_path}", level="info")
    return out_path


def prepare_subtitles_for_playback(
    imdb_id,
    media_type="movie",
    season=None,
    episode=None,
    max_per_lang=1,
    preferred_release="",
    langs=None,
    native_lang=None,
    dual_translate=None,
):
    """Fetch and download the best matching subtitle(s) for configured preferred language(s)."""
    from resources.lib.fanout import collect_bounded

    primary_iso = normalize_sub_iso(native_lang if native_lang is not None else Config.subs_language()) or "es"
    dual_1to1 = Config.subs_dual_translate() if dual_translate is None else bool(dual_translate)
    target_langs = [primary_iso]
    if dual_1to1 and "en" not in target_langs:
        target_langs.append("en")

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
        return (lang, download_subtitle_file(s.get("url"), target_name))

    downloaded_paths = []
    by_iso = {}
    try:
        results = collect_bounded(
            _worker,
            selected,
            max_workers=min(3, len(selected)),
            on_error=lambda _s, exc: log(f"Subtitle worker error: {exc}", level="debug"),
        )
        for iso, p in results:
            if p and os.path.exists(p):
                downloaded_paths.append(p)
                if iso not in by_iso:
                    by_iso[iso] = p
    except Exception as e:
        log(f"Error in prepare_subtitles_for_playback: {e}", level="debug")

    if dual_1to1 and primary_iso != "en" and "en" in by_iso:
        dual_name = f"Dual 1-1 [{primary_iso.upper()} + EN] - {imdb_id.split(':')[0]}.srt"
        dual_path = build_translated_dual_srt_file(
            by_iso["en"],
            target_lang=primary_iso,
            source_lang="en",
            output_name=dual_name,
        )
        if dual_path:
            downloaded_paths.insert(0, dual_path)

    return downloaded_paths
