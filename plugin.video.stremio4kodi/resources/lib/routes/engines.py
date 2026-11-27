# -*- coding: utf-8 -*-
"""Playback engines status & installer routes."""
import xbmc

from resources.lib import compat, ui
from resources.lib.config import Config


def manage_engines(router):
    """Displays engine status and allows user to install/repair Elementum and Horus."""
    from resources.lib import dependencies

    el_installed = dependencies.is_elementum_installed()
    ho_installed = dependencies.is_horus_installed()
    el_alive = router.resolver.is_engine_alive("Elementum")
    torr_engine = Config.torrent_engine()
    ace_engine = Config.acestream_engine()

    items = []

    if el_installed:
        status = "[COLOR lime][Instalado y Activo][/COLOR]" if el_alive else "[COLOR yellow][Instalado (Inactivo)][/COLOR]"
        items.append((f"Elementum: {status} — Reinstalar / Reparar", "install_elementum", "DefaultAddonProgram.png"))
    else:
        items.append(("Elementum: [COLOR red][No Instalado][/COLOR] — Click para Instalar", "install_elementum", "DefaultAddonProgram.png"))

    if ho_installed:
        items.append(("Horus (AceStream): [COLOR lime][Instalado][/COLOR] — Reinstalar / Actualizar", "install_horus", "DefaultAddonProgram.png"))
    else:
        items.append(("Horus (AceStream): [COLOR red][No Instalado][/COLOR] — Click para Instalar", "install_horus", "DefaultAddonProgram.png"))

    items.append(("Instalar / Reparar Ambos Motores", "install_both_engines", "DefaultAddonProgram.png"))

    torr_alive = router.resolver.is_engine_alive("TorrServer")
    torr_host = Config.torrserver_host()
    torr_port = Config.torrserver_port()
    torr_status = f"[COLOR lime][Activo ({torr_host}:{torr_port})][/COLOR]" if torr_alive else f"[COLOR yellow][No detectado ({torr_host}:{torr_port})][/COLOR]"
    items.append((f"TorrServer: {torr_status} — Configurar", "settings", "DefaultAddonProgram.png"))

    torznab_enabled = Config.torznab_enabled()
    torznab_url = Config.torznab_url()
    torznab_status = f"[COLOR lime][Activo ({torznab_url})][/COLOR]" if (torznab_enabled and torznab_url) else "[COLOR gray][Desactivado][/COLOR]"
    items.append((f"Torznab (Jackett/Prowlarr): {torznab_status} — Configurar", "settings", "DefaultAddonProgram.png"))

    if router.rd.is_configured():
        debrid_name = router.rd.get_active_provider_name()
        items.append((f"Debrid: [COLOR lime][Activo ({debrid_name})][/COLOR] — Ajustes", "settings", "DefaultAddonProgram.png"))
    else:
        items.append(("Debrid: [COLOR gray][No Configurado (P2P Directo)][/COLOR] — Ajustes", "settings", "DefaultAddonProgram.png"))

    items.append((f"Motor Torrent actual: [COLOR cyan]{torr_engine}[/COLOR]", "settings", "DefaultAddonProgram.png"))
    items.append((f"Motor AceStream actual: [COLOR cyan]{ace_engine}[/COLOR]", "settings", "DefaultAddonProgram.png"))

    for label, action, icon in items:
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            icon=icon,
        )
    ui.end_directory(router.handle, content_type="", cache_to_disc=False)


def install_elementum_route(router):
    from resources.lib import dependencies
    dependencies.install_elementum()
    compat.wait_for_abort(0.5)
    xbmc.executebuiltin("Container.Refresh")


def install_horus_route(router):
    from resources.lib import dependencies
    dependencies.install_horus()
    compat.wait_for_abort(0.5)
    xbmc.executebuiltin("Container.Refresh")


def install_both_engines_route(router):
    from resources.lib import dependencies
    dependencies.install_elementum()
    dependencies.install_horus()
    compat.wait_for_abort(0.5)
    xbmc.executebuiltin("Container.Refresh")
