# -*- coding: utf-8 -*-
"""Playback engines status & installer routes."""
import xbmc

from resources.lib import compat, ui
from resources.lib.config import Config


def manage_engines(router):
    """Displays engine status and puts Motor Integrado first (zero-Elementum option)."""
    from resources.lib import dependencies
    from resources.lib.engine import get_supervisor, install_dir, installed_tag, resolve_binary, resolve_library

    profile_dir, _ = Config.embedded_engine_dirs()
    dest_dir = install_dir(profile_dir, Config.ADDON_ID)
    emb_installed = bool(resolve_binary(dest_dir) or resolve_library(dest_dir))
    emb_alive = router.resolver.is_engine_alive("Integrado")
    emb_tag = installed_tag(dest_dir) or ""

    el_installed = dependencies.is_elementum_installed()
    ho_installed = dependencies.is_horus_installed()
    el_alive = router.resolver.is_engine_alive("Elementum")
    torr_engine = Config.torrent_engine()
    ace_engine = Config.acestream_engine()

    items = []

    if emb_alive:
        ver_str = f" {emb_tag}" if emb_tag else ""
        items.append((f"Motor Integrado{ver_str}: [COLOR lime][Activo (Plug & Play)][/COLOR] — Reparar / Reinstalar", "install_embedded", "DefaultNetwork.png"))
    elif emb_installed:
        items.append(("Motor Integrado: [COLOR yellow][Instalado (En reposo)][/COLOR] — Iniciar / Reparar", "install_embedded", "DefaultNetwork.png"))
    else:
        items.append(("Motor Integrado: [COLOR cyan][Listo para Auto-descargar][/COLOR] — Instalar ahora", "install_embedded", "DefaultNetwork.png"))

    if el_installed:
        status = "[COLOR lime][Instalado y Activo][/COLOR]" if el_alive else "[COLOR yellow][Instalado (Inactivo)][/COLOR]"
        items.append((f"Elementum (Opcional): {status} — Reinstalar / Reparar", "install_elementum", "DefaultAddonProgram.png"))
    else:
        items.append(("Elementum (Opcional): [COLOR gray][No Instalado][/COLOR] — Instalar manualmente", "install_elementum", "DefaultAddonProgram.png"))

    if ho_installed:
        items.append(("Horus (AceStream): [COLOR lime][Instalado][/COLOR] — Reinstalar / Actualizar", "install_horus", "DefaultAddonProgram.png"))
    else:
        items.append(("Horus (AceStream): [COLOR red][No Instalado][/COLOR] — Click para Instalar", "install_horus", "DefaultAddonProgram.png"))

    from resources.lib.acestream import AceStreamClient
    ace_host = Config.acestream_engine_host()
    ace_port = Config.acestream_engine_port()
    ace_alive = AceStreamClient.is_aceweb_alive(host=ace_host, port=ace_port, timeout=0.8)
    ace_status = f"[COLOR lime][Activo ({ace_host}:{ace_port})][/COLOR]" if ace_alive else f"[COLOR yellow][No detectado ({ace_host}:{ace_port})][/COLOR]"
    items.append((f"AceStream Engine (AceWeb): {ace_status} — Configurar", "settings", "DefaultNetwork.png"))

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


def install_embedded_route(router):
    import xbmcgui
    from resources.lib.engine import get_supervisor

    profile_dir, cache_root = Config.embedded_engine_dirs()
    dlg = xbmcgui.DialogProgress()
    dlg.create("Motor Integrado", "Preparando e iniciando motor local...")

    def _on_prog(done, total):
        if dlg.iscanceled():
            raise RuntimeError("Cancelado por el usuario")
        pct = min(99, max(5, int((done * 100) / total))) if total else 45
        dlg.update(pct, f"Descargando Motor Integrado ({done // 1024} KB)...")

    ok = False
    try:
        sup = get_supervisor()
        ok = sup.ensure_running(
            profile_dir=profile_dir,
            cache_root=cache_root,
            addon_id=Config.ADDON_ID,
            server_url=Config.embedded_engine_url(),
            download_if_missing=True,
            memory_cache_mb=Config.embedded_cache_mb(),
            progress_cb=_on_prog,
        )
    finally:
        try:
            dlg.close()
        except Exception:
            pass

    if ok:
        ui.show_notification("Motor Integrado activo y listo.")
    else:
        err = get_supervisor().last_error or "No se pudo iniciar Motor Integrado"
        ui.show_notification(err, icon=xbmcgui.NOTIFICATION_WARNING)
    compat.wait_for_abort(0.4)
    xbmc.executebuiltin("Container.Refresh")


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
