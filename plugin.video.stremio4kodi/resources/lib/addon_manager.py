# -*- coding: utf-8 -*-
"""
Stremio Addon Manager — CRUD, enable/disable toggle, and priority reordering.

Reads and persists ``stremio_addons`` + ``disabled_stremio_addons`` through
``compat.ADDON`` and invalidates cached manifests in ``CacheDB``.
"""
from urllib.parse import urlsplit

from resources.lib import compat
from resources.lib.config import Config
from resources.lib.textutil import validate_http_url


def normalize_addon_url(raw_url):
    """Validate and canonicalize a Stremio addon URL (stripping /manifest.json and trailing /)."""
    if not raw_url:
        return None
    cleaned = str(raw_url).strip()
    if cleaned.lower().startswith("stremio://"):
        cleaned = "https://" + cleaned[10:]
    try:
        valid = validate_http_url(cleaned)
    except ValueError:
        return None
    parsed = urlsplit(valid)
    path = parsed.path or ""
    if path.lower().endswith("/manifest.json"):
        path = path[:-14]
    rebuilt = f"{parsed.scheme}://{parsed.netloc}{path}".rstrip("/")
    return rebuilt


def _read_ordered_urls():
    """Return all configured addon URLs in priority order without filtering disabled entries."""
    urls = list(Config.stremio_addon_urls_all())
    seen = set()
    ordered = []
    for u in urls:
        key = u.rstrip("/")
        if key and key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def _invalidate_manifest_cache(cache=None):
    try:
        db = cache
        if db is None:
            from resources.lib.cache import CacheDB
            db = CacheDB()
        db.delete_prefix("manifest")
    except Exception:
        pass


def list_configured_addons():
    """Return list of addon dicts: {url, host, enabled, is_default} in priority order."""
    disabled = Config.disabled_stremio_addons()
    defaults = {u.rstrip("/") for u in Config.DEFAULT_ADDON_URLS}
    result = []
    for url in _read_ordered_urls():
        host = urlsplit(url).netloc or url
        result.append({
            "url": url,
            "host": host,
            "enabled": url not in disabled,
            "is_default": url in defaults,
        })
    return result


def save_addon_urls(urls, disabled_urls=None, cache=None):
    """Persist ordered addon URL list and disabled set via compat.ADDON."""
    seen = set()
    clean_urls = []
    for u in urls or []:
        norm = str(u).strip().rstrip("/")
        if norm and norm not in seen:
            seen.add(norm)
            clean_urls.append(norm)

    compat.ADDON.setSetting("stremio_addons", ";;".join(clean_urls))

    if disabled_urls is not None:
        clean_dis = sorted({u.strip().rstrip("/") for u in disabled_urls if u and u.strip().rstrip("/") in seen})
        compat.ADDON.setSetting("disabled_stremio_addons", ";;".join(clean_dis))

    _invalidate_manifest_cache(cache=cache)
    return clean_urls


def add_addon_url(raw_url, cache=None):
    """Normalize and append a Stremio addon URL if not already configured.

    Returns ``(ok, message_or_url)``.
    """
    norm = normalize_addon_url(raw_url)
    if not norm:
        return False, "URL no valida. Usa http:// o https://"

    urls = _read_ordered_urls()
    disabled = set(Config.disabled_stremio_addons())
    if norm in urls:
        if norm in disabled:
            disabled.discard(norm)
            save_addon_urls(urls, disabled_urls=disabled, cache=cache)
            return True, f"Addon reactivado: {urlsplit(norm).netloc}"
        return False, "Ese addon ya esta configurado."

    urls.append(norm)
    disabled.discard(norm)
    save_addon_urls(urls, disabled_urls=disabled, cache=cache)
    return True, norm


def remove_addon_url(url, cache=None):
    """Remove an addon URL from the configured list and disabled set."""
    target = str(url or "").strip().rstrip("/")
    urls = _read_ordered_urls()
    remaining = [u for u in urls if u != target]
    if len(remaining) == len(urls):
        return False
    disabled = set(Config.disabled_stremio_addons())
    disabled.discard(target)
    save_addon_urls(remaining, disabled_urls=disabled, cache=cache)
    return True


def toggle_addon_enabled(url, cache=None):
    """Toggle an addon between enabled and disabled without removing it.

    Returns the new boolean enabled state.
    """
    target = str(url or "").strip().rstrip("/")
    urls = _read_ordered_urls()
    if target not in urls:
        return False

    disabled = set(Config.disabled_stremio_addons())
    if target in disabled:
        disabled.remove(target)
        new_state = True
    else:
        disabled.add(target)
        new_state = False

    save_addon_urls(urls, disabled_urls=disabled, cache=cache)
    return new_state


def move_addon(url, direction, cache=None):
    """Move ``url`` up (direction=-1) or down (direction=+1) in priority order."""
    target = str(url or "").strip().rstrip("/")
    urls = _read_ordered_urls()
    if target not in urls:
        return False
    idx = urls.index(target)
    new_idx = idx + (-1 if direction < 0 else 1)
    if new_idx < 0 or new_idx >= len(urls):
        return False
    urls[idx], urls[new_idx] = urls[new_idx], urls[idx]
    save_addon_urls(urls, cache=cache)
    return True


def reset_default_addons(cache=None):
    """Restore the built-in default Stremio addon list with all enabled."""
    return save_addon_urls(list(Config.DEFAULT_ADDON_URLS), disabled_urls=set(), cache=cache)
