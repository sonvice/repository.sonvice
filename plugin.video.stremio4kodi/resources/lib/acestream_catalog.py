# -*- coding: utf-8 -*-
"""
AceStream Catalog Classifier & UX Search Ranking.

Segments raw AceStream channels (IPFS JSON, M3U/M3U8, live search) by:
  - Country (Espana first, then major countries, avoiding sparse 1-item clutter)
  - Category (Deportes, Cine y Series, TV Generalista, Documentales y Ciencia,
    Noticias, Infantil, Musica, Otros, Adultos (+18))
  - Accent-insensitive token search with relevance ranking.
"""
import re
import unicodedata
from collections import OrderedDict

from resources.lib.textutil import clean_text

CATEGORY_ORDER = [
    "Deportes",
    "Cine y Series",
    "TV Generalista",
    "Documentales y Ciencia",
    "Noticias",
    "Infantil",
    "Musica",
    "Otros",
    "Adultos (+18)",
]

CATEGORY_ICONS = {
    "Deportes": "DefaultPVRTVChannels.png",
    "Cine y Series": "DefaultMovies.png",
    "TV Generalista": "DefaultTVShows.png",
    "Documentales y Ciencia": "DefaultGenre.png",
    "Noticias": "DefaultRecentlyAddedEpisodes.png",
    "Infantil": "DefaultFavourites.png",
    "Musica": "DefaultMusicVideos.png",
    "Adultos (+18)": "DefaultAddonProgram.png",
    "Otros": "DefaultFolder.png",
}

_COUNTRY_TAG_MAP = {
    "ES": "Espana",
    "SP": "Espana",
    "ESP": "Espana",
    "RU": "Rusia",
    "RUS": "Rusia",
    "PL": "Polonia",
    "POL": "Polonia",
    "DE": "Alemania",
    "GER": "Alemania",
    "UK": "Reino Unido",
    "GB": "Reino Unido",
    "US": "Estados Unidos",
    "USA": "Estados Unidos",
    "UA": "Ucrania",
    "UKR": "Ucrania",
    "FR": "Francia",
    "FRA": "Francia",
    "IT": "Italia",
    "ITA": "Italia",
    "PT": "Portugal",
    "POR": "Portugal",
    "TR": "Turquia",
    "TUR": "Turquia",
    "BE": "Belgica",
    "NL": "Paises Bajos",
    "GE": "Georgia",
    "AR": "Latinoamerica",
    "MX": "Latinoamerica",
    "CO": "Latinoamerica",
    "CL": "Latinoamerica",
    "BR": "Latinoamerica",
    "PE": "Latinoamerica",
    "VE": "Latinoamerica",
    "EC": "Latinoamerica",
    "UY": "Latinoamerica",
    "BG": "Europa del Este",
    "CZ": "Europa del Este",
    "SK": "Europa del Este",
    "RO": "Europa del Este",
    "AL": "Europa del Este",
    "GR": "Europa del Este",
    "HU": "Europa del Este",
    "HR": "Europa del Este",
    "RS": "Europa del Este",
    "EST": "Europa del Este",
    "LIT": "Europa del Este",
    "LT": "Europa del Este",
    "LV": "Europa del Este",
}

_COUNTRY_NAME_PATTERNS = [
    (r"(?i)\b(spain|espana|españa|castellano)\b", "Espana"),
    (r"(?i)\b(mexico|méxico|colombia|argentina|chile|peru|perú|brasil|brazil|latino|ecuador|venezuela|uruguay)\b", "Latinoamerica"),
    (r"(?i)\b(germany|deutschland|alemania)\b", "Alemania"),
    (r"(?i)\b(poland|polska|polonia)\b", "Polonia"),
    (r"(?i)\b(france|francia)\b", "Francia"),
    (r"(?i)\b(italy|italia)\b", "Italia"),
    (r"(?i)\b(portugal)\b", "Portugal"),
    (r"(?i)\b(turkey|turkiye|turquia)\b", "Turquia"),
    (r"(?i)\b(ukraine|ucrania|украин|україн|київ|киев)\b", "Ucrania"),
    (r"(?i)\b(russia|rusia|россия)\b", "Rusia"),
    (r"(?i)\b(united kingdom|britain|reino unido)\b", "Reino Unido"),
    (r"(?i)\b(united states|estados unidos)\b", "Estados Unidos"),
    (r"(?i)\b(ex-yu|hungarian|czech|slovak|romania|bulgaria|serbia|croatia|greece)\b", "Europa del Este"),
]

_SPANISH_BRANDS_RE = re.compile(
    r"(?i)(?:\b(?:movistar|m\+|m\.\s*(?:liga|deportes|estrenos|accion|comedia|drama|cine|series|vamos|golf|f1|ell|clasicos)|"
    r"laliga|la\s*liga|dazn\s*(?:1|2|3|4|f1|motogp|la\s*liga|mundial)|antena\s*3|telecinco|cuatro|la\s*sexta|lasexta|"
    r"rtve|tve|la\s*1\b|la\s*2\b|vamos|gol\s*(?:play|tv|mundial)|elcano|shickat|new\s*era|deportes|"
    r"barca|real\s*madrid|teledeporte|tdp|boing|clan\s*tve|mega\b|neox|nova\b|fdf|energy\b|atreseries|"
    r"24h\s*tve|dmax\s*es|eurosport\s*[12]\s*es|canal\s*cocina|historia\s*es|odisea)\b)"
)

_ADULT_RE = re.compile(
    r"(?i)(?:\b(?:18\+|xxx|porn|adult|redtraffic|brazzers|playboy|hustler|dorcel|penthouse|"
    r"vivid|private\s*tv|erotic|erox|sex|milf|anal|blowjob|cuckold|lesbian|babes|nudist|barely\s*legal|"
    r"blue\s*hustler|xxl|pinko|centoxcento|venus|sextreme|redlight|evil\s*angel)\b|\(18\+\))"
)

_SPORTS_RE = re.compile(
    r"(?i)(?:sport|deport|futbol|football|fútbol|liga|dazn|movistar\s*(?:deport|liga|golf|f1|vamos)|"
    r"m\.\s*(?:liga|deport|vamos|golf|f1)|eurosport|espn|arena\s*sport|match!|матч|setanta|bein|"
    r"premier|f1|formula|motogp|moto\s*gp|tenis|tennis|nba|nfl|nhl|mlb|ufc|box|fight|golf|"
    r"wrestling|wwe|vamos|gol\s*(?:tv|play|mundial)|teledeporte|tdp|viasat\s*sport|eleven|"
    r"sky\s*sport|tnt\s*sport|bt\s*sport|super\s*sport|diema|khl|кхл|футбол|спорт|хоккей|бокс|боец|"
    r"horse\s*and\s*country|racing|motor|rally|cycling|ciclismo)"
)

_MOVIES_SERIES_RE = re.compile(
    r"(?i)(?:cine|cinema|sinema|film|movie|кино|фильм|сериал|serial|hbo|axn|warner|paramount|amc|"
    r"fox\s*(?:life|crime|action|movies)|syfy|sci-fi|scifi|action|horror|thriller|comedy|комеди|"
    r"драма|боевик|фантастик|дом\s*кино|тнт|стс|tv1000|viasat\s*tv1000|hollywood|star\s*(?:cinema|family|movies)|"
    r"universal|tcm|sundance|rakuten|movistar\s*(?:cine|estrenos|accion|comedia|drama|series|clasicos)|"
    r"m\+\s*(?:cine|estrenos|accion|comedia|drama|series)|atreseries|fdf|neox|nova|scream|detective|klasik|primastar|prima\s*star)"
)

_NEWS_RE = re.compile(
    r"(?i)(?:news|noticias|новости|24\s*h|24h|cnn|bbc\s*world|euronews|al\s*jazeera|bloomberg|"
    r"cnbc|msnbc|rbc|рбк|россия\s*24|москва\s*24|известия|инфо|info|tvn24|polsat\s*news|n-tv|"
    r"welt|bfm|cnews|sky\s*news|fox\s*news|france\s*24|\bdw\b|rt\s*news|senado)"
)

_DOCS_RE = re.compile(
    r"(?i)(?:discovery|discoveries|nat\s*geo|national\s*geographic|history|история|animal\s*planet|"
    r"science|наука|\bdoc\b|docu|документал|travel|путешеств|nature|природ|viasat\s*(?:explore|history|nature)|"
    r"curiosity|odisea|historia|caza|pesca|охота|рыбалка|дикая|моя\s*планета|живая\s*планета|"
    r"эврика|galaxy|космос|dmax|tlc|hgtv|food|кухня|еда|cocina|viajar|cultura|культура|\barte\b|belgesel)"
)

_KIDS_RE = re.compile(
    r"(?i)(?:disney|cartoon|nick|nickelodeon|boomerang|kids|child|baby|junior|clan|boing|"
    r"детск|карусель|мульт|мультик|тижи|tiji|gulli|jimjam|baby\s*tv|duck\s*tv|minimini|teletoon|"
    r"kika|super\s*rtl|cbeebies|cbbc|aladdin)"
)

_MUSIC_RE = re.compile(
    r"(?i)(?:music|musik|музык|mtv|vh1|mezzo|rock|hits|radio|радио|шансон|жара|ру\s*тв|ru\.tv|"
    r"муз|bridge|europa\s*plus|tnt\s*music|ocko|eska|polo\s*tv|4fun|deluxe\s*music|trace|mcm|"
    r"kiss|clubbing|jazz|classic\s*music)"
)

_GENERAL_TV_RE = re.compile(
    r"(?i)(?:первый|россия\s*1|нтв|рен\s*тв|пятый|твц|тв-3|звезда|пятница|\bю\b|суббота|\bче\b|"
    r"\bмир\b|отр|спас|antena\s*3|telecinco|cuatro|la\s*sexta|lasexta|\bla\s*1\b|\bla\s*2\b|"
    r"rtve|tve|bbc\s*(?:one|two|1|2)|itv\s*\d|channel\s*[45]|ard|zdf|rtl|sat\.?1|prosieben|vox|"
    r"tf1|france\s*[2345]|m6|rai\s*[123]|canale\s*5|italia\s*1|tvp\s*[12]|\btvn\b|\bpolsat\b|"
    r"rtp\s*[12]|sic|tvi|1\+1|ictv|стб|інтер|новый\s*канал|trt\s*1|atv|nbc|cbs|abc|\bfox\b)"
)


def normalize_search_text(text):
    """Lowercase and strip accents for accent-insensitive search."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", str(text))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def clean_channel_title(title):
    """Remove spam URLs, tracker noise, emojis, and duplicate separators."""
    if not title:
        return "Canal AceStream"
    t = str(title)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(
        r"(?i)(?:-->\s*NEW\s*ERA|\b(?:elcano\.top|zeronet|shickat\.online|shickat\.blog|shickat\.me|shickat|ipfs\.io|ipns|NEW\s*ERA)\b)",
        "",
        t,
    )
    t = re.sub(r"\|\s*\|+", " ", t)
    t = re.sub(r"[\s\|]+$", "", t)
    t = re.sub(r"^[\s\|]+", "", t)
    t = clean_text(t)
    t = " ".join(t.split())
    return t if t else (clean_text(str(title)) or "Canal AceStream")


def classify_country(title, existing_group=""):
    """Infer country name from channel title and optional existing group."""
    raw = f"{title or ''} {existing_group or ''}"

    # 1. Explicit [XX], (XX), "XX:", or "XX |" tags
    for m in re.findall(r"[\[\(]([A-Za-z]{2,3})[\]\)]|^([A-Z]{2})\s*[:|]", title or ""):
        code = (m[0] or m[1]).upper()
        if code in _COUNTRY_TAG_MAP:
            return _COUNTRY_TAG_MAP[code]

    # 2. Explicit country names
    for pattern, country in _COUNTRY_NAME_PATTERNS:
        if re.search(pattern, raw):
            return country

    # 3. Spanish brands & broadcasters
    if _SPANISH_BRANDS_RE.search(raw):
        return "Espana"

    # 4. Ukrainian vs Russian Cyrillic
    if re.search(r"[іїєґІЇЄҐ]", raw) or re.search(r"(?i)\b(1\+1|ictv|стб|інтер)\b", raw):
        return "Ucrania"
    if re.search(r"[а-яА-ЯёЁ]", raw):
        return "Rusia"

    # 5. Other recognizable national broadcasters
    if re.search(r"(?i)\b(polsat|tvp|tvn|canal\+\s*pol|eleven\s*sports\s*\d|puls)\b", raw):
        return "Polonia"
    if re.search(r"(?i)\b(sky\s*sport\s*de|sky\s*bundesliga|zdf|ard|rtl|prosieben|sat\.?1|kabel\s*eins|vox|dazn\s*\d\s*bar|salzwedel)\b", raw):
        return "Alemania"
    if re.search(r"(?i)\b(bbc|itv|sky\s*sports|tnt\s*sports|bt\s*sport|premier\s*sports|channel\s*4|film4|sky\s*cinema|sky\s*atlantic)\b", raw):
        return "Reino Unido"
    if re.search(r"(?i)\b(espn|fox\s*sports|nbc|cbs|abc\b|cnn|msnbc|cnbc|nfl|nba\s*tv|mlb|nhl|usa\s*network)\b", raw):
        return "Estados Unidos"
    if re.search(r"(?i)\b(tf1|france\s*\d|m6\b|rmc\s*sport|canal\+\s*fr|bein\s*sports\s*fr|cnews|bfm)\b", raw):
        return "Francia"
    if re.search(r"(?i)\b(rai\s*\d|rai\s*sport|mediaset|canale\s*5|italia\s*1|sky\s*sport\s*it|dazn\s*it|telechiara)\b", raw):
        return "Italia"
    if re.search(r"(?i)\b(sport\s*tv|rtp\s*\d|sic\b|tvi\b|btv\b|benfica|porto\s*canal|liga\s*nos)\b", raw):
        return "Portugal"
    if re.search(r"(?i)\b(tyc\s*sports|win\s*sports|directv|sportv|globo|tudn|azteca|televisa|caracol|rcn)\b", raw):
        return "Latinoamerica"
    if re.search(r"(?i)\b(trt\s*\d|trt\s*spor|trt\s*belgesel|bein\s*sports\s*tr|s\s*sport|a\s*spor|sinematv)\b", raw):
        return "Turquia"

    return "Internacional"


def classify_category(title, existing_group=""):
    """Infer clean category from channel title and optional existing group."""
    raw = f"{title or ''} {existing_group or ''}"
    if _ADULT_RE.search(raw):
        return "Adultos (+18)"
    if _SPORTS_RE.search(raw):
        return "Deportes"
    if _KIDS_RE.search(raw):
        return "Infantil"
    if _NEWS_RE.search(raw):
        return "Noticias"
    if _DOCS_RE.search(raw):
        return "Documentales y Ciencia"
    if _MUSIC_RE.search(raw):
        return "Musica"
    if _MOVIES_SERIES_RE.search(raw):
        return "Cine y Series"
    if _GENERAL_TV_RE.search(raw):
        return "TV Generalista"
    return "Otros"


def enrich_channel(ch):
    """Return a copy of channel dict enriched with cleaned title, country, and category."""
    item = dict(ch)
    raw_title = item.get("raw_title") or item.get("title") or "Canal AceStream"
    existing_group = item.get("group") or ""
    country = item.get("country") or classify_country(raw_title, existing_group)
    category = item.get("category") or classify_category(raw_title, existing_group)

    item["raw_title"] = raw_title
    item["title"] = clean_channel_title(raw_title)
    item["country"] = country
    item["category"] = category
    if not existing_group or existing_group.lower() in ("otros", "other", "en directo"):
        item["group"] = category
    item.setdefault("hash_type", "id")
    return item


def get_countries(channels):
    """Return ordered country list: Espana first, then by count desc, Internacional last."""
    counts = {}
    for ch in channels:
        c = ch.get("country") or classify_country(ch.get("raw_title") or ch.get("title", ""), ch.get("group", ""))
        counts[c] = counts.get(c, 0) + 1

    def _sort_key(pair):
        name, count = pair
        if name == "Espana":
            return (0, -count, name)
        if name == "Internacional":
            return (2, -count, name)
        return (1, -count, name)

    return [{"name": name, "count": count} for name, count in sorted(counts.items(), key=_sort_key)]


def get_categories(channels):
    """Return ordered category list following CATEGORY_ORDER."""
    counts = {}
    for ch in channels:
        cat = ch.get("category") or classify_category(ch.get("raw_title") or ch.get("title", ""), ch.get("group", ""))
        counts[cat] = counts.get(cat, 0) + 1

    ordered = OrderedDict()
    for cat in CATEGORY_ORDER:
        if cat in counts:
            ordered[cat] = counts[cat]
    for cat, count in sorted(counts.items()):
        if cat not in ordered:
            ordered[cat] = count

    return [
        {"name": name, "count": count, "icon": CATEGORY_ICONS.get(name, "DefaultFolder.png")}
        for name, count in ordered.items()
    ]


def filter_and_rank_channels(channels, country="", category="", query=""):
    """Filter channels by optional country, category, and query, ranked for fast 10-foot scanning."""
    norm_country = normalize_search_text(country).strip()
    norm_cat = normalize_search_text(category).strip()
    norm_q = normalize_search_text(query).strip()
    raw_tokens = re.findall(r"[a-z0-9]+", norm_q) if norm_q else []
    tokens = [t for t in raw_tokens if len(t) >= 2] or raw_tokens

    matched = []
    for ch in channels:
        c = ch.get("country") or classify_country(ch.get("raw_title") or ch.get("title", ""), ch.get("group", ""))
        cat = ch.get("category") or classify_category(ch.get("raw_title") or ch.get("title", ""), ch.get("group", ""))

        if norm_country and normalize_search_text(c) != norm_country:
            continue
        if norm_cat and normalize_search_text(cat) != norm_cat:
            continue

        title_norm = normalize_search_text(ch.get("title", ""))
        raw_norm = normalize_search_text(ch.get("raw_title", ""))
        group_norm = normalize_search_text(ch.get("group", ""))
        haystack = f"{title_norm} {raw_norm} {group_norm} {normalize_search_text(c)} {normalize_search_text(cat)}"

        relevance = 3
        if norm_q:
            if norm_q == title_norm:
                relevance = 0
            elif title_norm.startswith(norm_q):
                relevance = 1
            elif norm_q in title_norm or (tokens and all(tok in title_norm for tok in tokens)):
                relevance = 2
            elif norm_q in haystack or (tokens and all(tok in haystack for tok in tokens)):
                relevance = 3
            else:
                continue

        is_es = 0 if c == "Espana" else 1
        is_sport = 0 if cat == "Deportes" else 1
        votes = (ch.get("ups", 0) or 0) - (ch.get("downs", 0) or 0)
        matched.append(((relevance, is_es, is_sport, -votes, title_norm), ch))

    matched.sort(key=lambda pair: pair[0])
    return [ch for _key, ch in matched]
