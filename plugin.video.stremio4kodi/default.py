# -*- coding: utf-8 -*-
"""
Stremio for Kodi — Entry Point
Parses the plugin:// URL and dispatches to the appropriate handler.
"""
import sys
import traceback

try:
    from resources.lib.router import Router
    router = Router()
    router.dispatch(sys.argv)
except Exception as e:
    error_msg = str(e)
    tb = traceback.format_exc()
    try:
        import xbmc
        xbmc.log(f"[Stremio4Kodi] FATAL: {error_msg}", xbmc.LOGERROR)
        xbmc.log(f"[Stremio4Kodi] {tb}", xbmc.LOGERROR)
    except Exception:
        pass
    try:
        import xbmcgui
        from resources.lib.textutil import sanitize_user_error
        friendly = sanitize_user_error(e, fallback="Ocurrio un error inesperado. Revisa el registro de Kodi.")
        xbmcgui.Dialog().ok("Stremio4Kodi", friendly)
    except Exception:
        pass
