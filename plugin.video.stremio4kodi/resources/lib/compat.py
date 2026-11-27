# -*- coding: utf-8 -*-
"""
Kodi version-compatibility funnel (Kodi 19 Matrix through Kodi 22+).

Centralizes:
- AddonProxy (prevents stale cached xbmcaddon.Addon() settings across processes)
- Raw getSetting() boolean/int parsing (avoids Kodi getSettingBool/Int bugs)
- VideoInfoTag vs legacy ListItem.setInfo('video', ...) metadata
- System.AddonIsEnabled checks (never confuses disabled addons with enabled ones)
- Abort-aware waits via xbmc.Monitor.waitForAbort
"""
import os
import re

try:
    import xbmc
    import xbmcaddon
    import xbmcgui
    import xbmcvfs
except ImportError:  # Allows non-Kodi unit testing
    xbmc = None
    xbmcaddon = None
    xbmcgui = None
    xbmcvfs = None

_FALLBACK_ADDON_ID = "plugin.video.stremio4kodi"
_FALLBACK_ADDON_NAME = "Stremio for Kodi"


class _NullAddon:
    """Minimal fallback when running completely outside Kodi without stubs."""

    def __init__(self):
        self._settings = {}

    def getAddonInfo(self, key):
        if key == "id":
            return _FALLBACK_ADDON_ID
        if key == "name":
            return _FALLBACK_ADDON_NAME
        if key == "path":
            return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if key == "profile":
            return os.path.join(os.path.expanduser("~"), ".stremio4kodi_test")
        return ""

    def getSetting(self, key):
        return self._settings.get(key, "")

    def setSetting(self, key, value):
        self._settings[key] = str(value)

    def getLocalizedString(self, string_id):
        return ""

    def openSettings(self):
        return None


class AddonProxy:
    """
    Plain-Python proxy around xbmcaddon.Addon() that reloads automatically whenever
    userdata settings.xml changes on disk (mtime_ns, size).
    """

    def __init__(self, factory):
        self._factory = factory
        self._addon = factory()
        self._settings_file = None
        self._fingerprint = self._stat()

    def _resolve_settings_file(self):
        if self._settings_file is not None:
            return self._settings_file
        try:
            profile = self._addon.getAddonInfo("profile")
            if xbmcvfs is not None and profile:
                profile = xbmcvfs.translatePath(profile)
            if profile:
                self._settings_file = os.path.join(profile, "settings.xml")
        except Exception:
            self._settings_file = ""
        return self._settings_file

    def _stat(self):
        path = self._resolve_settings_file()
        if not path:
            return None
        try:
            info = os.stat(path)
            return (getattr(info, "st_mtime_ns", int(info.st_mtime * 1e9)), info.st_size)
        except OSError:
            return None

    def _current(self):
        fingerprint = self._stat()
        if fingerprint != self._fingerprint:
            self._fingerprint = fingerprint
            self._addon = self._factory()
        return self._addon

    def refresh(self):
        self._fingerprint = self._stat()
        self._addon = self._factory()
        return self._addon

    def openSettings(self):
        try:
            self._factory().openSettings()
        finally:
            self.refresh()

    def __getattr__(self, name):
        if name.startswith(("getSetting", "setSetting")):
            return getattr(self._current(), name)
        return getattr(self._addon, name)


def _create_addon():
    if xbmcaddon is not None:
        try:
            return xbmcaddon.Addon()
        except Exception:
            try:
                return xbmcaddon.Addon(_FALLBACK_ADDON_ID)
            except Exception:
                pass
    return _NullAddon()


ADDON = AddonProxy(_create_addon)


def get_addon_id():
    try:
        return ADDON.getAddonInfo("id") or _FALLBACK_ADDON_ID
    except Exception:
        return _FALLBACK_ADDON_ID


def get_addon_name():
    try:
        return ADDON.getAddonInfo("name") or _FALLBACK_ADDON_NAME
    except Exception:
        return _FALLBACK_ADDON_NAME


ADDON_ID = get_addon_id()
ADDON_NAME = get_addon_name()


def L(string_id, fallback=""):
    """Return localized string for string_id from strings.po, falling back safely."""
    try:
        val = ADDON.getLocalizedString(int(string_id))
        if val:
            return val
    except Exception:
        pass
    return fallback


def translate_path(path):
    if xbmcvfs is not None:
        try:
            return xbmcvfs.translatePath(path)
        except Exception:
            pass
    return path


def addon_path():
    try:
        raw = ADDON.getAddonInfo("path")
        if raw:
            return translate_path(raw)
    except Exception:
        pass
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def addon_profile_dir():
    """Return and ensure the writable per-user addon_data directory."""
    path = ""
    try:
        raw = ADDON.getAddonInfo("profile")
        if raw:
            path = translate_path(raw)
    except Exception:
        path = ""
    if not path:
        path = translate_path(f"special://profile/addon_data/{get_addon_id()}/")
    if path and not os.path.exists(path):
        os.makedirs(path, exist_ok=True)
    return path


def addon_media_path(name):
    return os.path.join(addon_path(), "resources", "media", name)


def setting_str(key, default=""):
    try:
        val = ADDON.getSetting(key)
        return val if val not in (None, "") else default
    except Exception:
        return default


def setting_bool(key, default=False):
    """Parse boolean setting from raw getSetting() string reliably across Kodi versions."""
    raw = setting_str(key, "").strip().lower()
    if raw == "true":
        return True
    if raw == "false":
        return False
    return bool(default)


def setting_int(key, default=0, minimum=None, maximum=None):
    """Parse integer setting from raw getSetting() string reliably across Kodi versions."""
    raw = setting_str(key, "").strip()
    if not raw:
        val = int(default)
    else:
        try:
            val = int(float(raw))
        except (ValueError, TypeError):
            val = int(default)
    if minimum is not None and val < minimum:
        val = minimum
    if maximum is not None and val > maximum:
        val = maximum
    return val


_KODI_MAJOR = None


def kodi_major_version():
    """Parse Kodi major version from System.BuildVersion, cached."""
    global _KODI_MAJOR
    if _KODI_MAJOR is None:
        build = ""
        if xbmc is not None:
            try:
                build = xbmc.getInfoLabel("System.BuildVersion") or ""
            except Exception:
                build = ""
        match = re.match(r"\s*(\d+)", build)
        _KODI_MAJOR = int(match.group(1)) if match else 20
    return _KODI_MAJOR


def reset_cached_version():
    """Reset cached Kodi version (for unit tests)."""
    global _KODI_MAJOR
    _KODI_MAJOR = None


def is_addon_enabled(addon_id):
    """True only if addon_id is installed AND enabled in Kodi."""
    if xbmc is None or not addon_id:
        return False
    try:
        if xbmc.getCondVisibility(f"System.AddonIsEnabled({addon_id})"):
            return True
        # Kodi 19 fallback: AddonIsEnabled exists since Matrix, but if stubbed only with HasAddon
        return False
    except Exception:
        return False


def wait_for_abort(seconds):
    """
    Sleep up to `seconds` while pumping Kodi abort/window callbacks.
    Returns True if Kodi requested abort. Never passes <= 0 to waitForAbort (infinite in Kodi).
    """
    try:
        secs = float(seconds)
    except (TypeError, ValueError):
        secs = 0.05
    if secs <= 0:
        secs = 0.001
    if xbmc is not None:
        try:
            return bool(xbmc.Monitor().waitForAbort(secs))
        except Exception:
            try:
                xbmc.sleep(max(1, int(secs * 1000)))
            except Exception:
                pass
            return False
    import time
    time.sleep(secs)
    return False


def abort_requested():
    if xbmc is not None:
        try:
            return bool(xbmc.Monitor().abortRequested())
        except Exception:
            return False
    return False


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v not in (None, "")]
    return [str(v).strip() for v in str(value).split(",") if v.strip()]


def _identity(value):
    return value


_VIDEO_INFO_SETTERS = {
    "title": ("setTitle", _identity),
    "originaltitle": ("setOriginalTitle", _identity),
    "tvshowtitle": ("setTvShowTitle", _identity),
    "plot": ("setPlot", _identity),
    "plotoutline": ("setPlotOutline", _identity),
    "genre": ("setGenres", _as_list),
    "year": ("setYear", int),
    "season": ("setSeason", int),
    "episode": ("setEpisode", int),
    "rating": ("setRating", float),
    "duration": ("setDuration", int),
    "mediatype": ("setMediaType", _identity),
    "premiered": ("setPremiered", _identity),
    "aired": ("setFirstAired", _identity),
    "imdbnumber": ("setIMDBNumber", _identity),
    "mpaa": ("setMpaa", _identity),
    "director": ("setDirectors", _as_list),
    "writer": ("setWriters", _as_list),
    "country": ("setCountries", _as_list),
    "studio": ("setStudios", _as_list),
    "trailer": ("setTrailer", _identity),
}


def set_video_info(list_item, info):
    """Apply video metadata dict to ListItem on Kodi 19 (setInfo) and Kodi 20+ (InfoTagVideo)."""
    if not info or list_item is None:
        return
    if kodi_major_version() >= 20:
        tag_getter = getattr(list_item, "getVideoInfoTag", None)
        tag = tag_getter() if callable(tag_getter) else None
        if tag is not None:
            for key, value in info.items():
                if value in (None, ""):
                    continue
                spec = _VIDEO_INFO_SETTERS.get(key)
                if not spec:
                    continue
                setter_name, transform = spec
                setter = getattr(tag, setter_name, None)
                if setter is None:
                    continue
                try:
                    if key == "rating":
                        setter(float(value), 0, "imdb", True)
                    else:
                        setter(transform(value))
                except TypeError:
                    try:
                        setter(transform(value))
                    except Exception:
                        continue
                except Exception:
                    continue
            return

    legacy = {
        key: value
        for key, value in info.items()
        if key in _VIDEO_INFO_SETTERS and value not in (None, "")
    }
    if legacy and hasattr(list_item, "setInfo"):
        try:
            list_item.setInfo("video", legacy)
        except Exception:
            pass


def set_resume_point(list_item, position, total=0.0):
    """Apply resume position/total time on Kodi 19 and Kodi 20+."""
    if list_item is None:
        return
    pos = float(position or 0.0)
    tot = float(total or 0.0)
    if kodi_major_version() >= 20:
        tag_getter = getattr(list_item, "getVideoInfoTag", None)
        tag = tag_getter() if callable(tag_getter) else None
        setter = getattr(tag, "setResumePoint", None) if tag is not None else None
        if setter is not None:
            try:
                setter(pos, tot)
            except Exception:
                pass
    list_item.setProperty("ResumeTime", str(pos))
    list_item.setProperty("StartOffset", str(pos))
    if tot > 0:
        list_item.setProperty("TotalTime", str(tot))


def set_watched(list_item, watched):
    """Mark ListItem watched/unwatched on Kodi 19 and Kodi 20+."""
    if list_item is None:
        return
    if kodi_major_version() >= 20:
        tag_getter = getattr(list_item, "getVideoInfoTag", None)
        tag = tag_getter() if callable(tag_getter) else None
        setter = getattr(tag, "setPlaycount", None) if tag is not None else None
        if setter is not None:
            try:
                setter(1 if watched else 0)
                return
            except Exception:
                pass
    if hasattr(list_item, "setInfo"):
        try:
            list_item.setInfo("video", {"playcount": 1 if watched else 0, "overlay": 5 if watched else 4})
        except Exception:
            pass
