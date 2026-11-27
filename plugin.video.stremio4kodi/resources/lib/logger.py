# -*- coding: utf-8 -*-
"""
Logger — Centralized logging backed by compat.ADDON proxy.
"""
try:
    import xbmc
except ImportError:
    xbmc = None

from resources.lib import compat

ADDON_ID = compat.ADDON_ID

if xbmc is not None:
    LEVELS = {
        "debug": xbmc.LOGDEBUG,
        "info": xbmc.LOGINFO,
        "warning": xbmc.LOGWARNING,
        "error": xbmc.LOGERROR,
    }
else:
    LEVELS = {"debug": 0, "info": 1, "warning": 2, "error": 3}


def log(message, level="debug"):
    """Log a message with the addon prefix."""
    setting = compat.setting_str("log_level", "Info").lower()
    if setting == "info" and level == "debug":
        return

    if xbmc is not None:
        xbmc_level = LEVELS.get(level, xbmc.LOGDEBUG)
        xbmc.log(f"[{ADDON_ID}] [{level.upper()}] {message}", xbmc_level)
