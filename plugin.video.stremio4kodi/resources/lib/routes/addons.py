# -*- coding: utf-8 -*-
"""Interactive Stremio Addons Manager route (add via keyboard or QR, toggle, reorder, remove)."""
import xbmcgui
import xbmcplugin

from resources.lib import addon_manager, compat, ui
from resources.lib.textutil import clean_text


def manage_stremio_addons(router):
    """Open an interactive Kodi select loop to manage configured Stremio addons."""
    if router.handle >= 0:
        xbmcplugin.endOfDirectory(router.handle, succeeded=False)
        compat.wait_for_abort(0.1)

    while not compat.abort_requested():
        addons = addon_manager.list_configured_addons()
        options = []
        for entry in addons:
            status = "[COLOR lime][Activo][/COLOR]" if entry["enabled"] else "[COLOR grey][Desactivado][/COLOR]"
            options.append(f"{status} {entry['host']}  [COLOR darkgrey]({entry['url']})[/COLOR]")

        idx_add_kbd = len(options)
        options.append("[COLOR cyan]+ Anadir addon por teclado[/COLOR]")
        idx_add_qr = len(options)
        options.append("[COLOR cyan]+ Anadir addon desde el movil (QR)[/COLOR]")
        idx_reset = len(options)
        options.append("[COLOR yellow]Restaurar addons por defecto[/COLOR]")

        choice = xbmcgui.Dialog().select("Gestor de Addons Stremio", options)
        if choice < 0:
            break

        if choice == idx_add_kbd:
            raw_url = ui.show_input("URL del addon Stremio (ej: https://.../manifest.json)")
            if raw_url:
                ok, info = addon_manager.add_addon_url(raw_url, cache=router.cache)
                ui.show_notification(info if ok else clean_text(info))
            continue

        if choice == idx_add_qr:
            from resources.lib.websetup.lan_input import prompt_text_via_qr

            raw_url = prompt_text_via_qr(
                title="Anadir Addon Stremio (QR)",
                prompt_label="Pega la URL de manifest.json o https:// del addon Stremio:",
                placeholder="https://torrentio.strem.fun/manifest.json",
            )
            if raw_url:
                ok, info = addon_manager.add_addon_url(raw_url, cache=router.cache)
                ui.show_notification(info if ok else clean_text(info))
            continue

        if choice == idx_reset:
            addon_manager.reset_default_addons(cache=router.cache)
            ui.show_notification("Addons por defecto restaurados.")
            continue

        selected = addons[choice]
        toggle_label = "Desactivar temporalmente" if selected["enabled"] else "Activar addon"
        actions = [
            toggle_label,
            "Subir prioridad",
            "Bajar prioridad",
            "Eliminar addon",
        ]
        act = xbmcgui.Dialog().select(clean_text(selected["host"]), actions)
        if act < 0:
            continue
        if act == 0:
            new_state = addon_manager.toggle_addon_enabled(selected["url"], cache=router.cache)
            state_txt = "activado" if new_state else "desactivado"
            ui.show_notification(f"{selected['host']} {state_txt}.")
        elif act == 1:
            if not addon_manager.move_addon(selected["url"], -1, cache=router.cache):
                ui.show_notification("Ya esta en la primera posicion.")
        elif act == 2:
            if not addon_manager.move_addon(selected["url"], 1, cache=router.cache):
                ui.show_notification("Ya esta en la ultima posicion.")
        elif act == 3:
            if addon_manager.remove_addon_url(selected["url"], cache=router.cache):
                ui.show_notification(f"{selected['host']} eliminado.")
