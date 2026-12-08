# -*- coding: utf-8 -*-
"""AceStream, Sports Agenda, and VPN toggle routes."""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib import compat, ui
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.textutil import clean_text, sanitize_user_error


def get_manual_acestream_history():
    try:
        history_file = os.path.join(compat.addon_profile_dir(), "acestream_history.json")
        if os.path.exists(history_file):
            with open(history_file, "r", encoding="utf-8") as f:
                items = json.load(f)
                if isinstance(items, list):
                    return items[:2]
    except Exception as e:
        log(f"Error reading acestream history: {e}", level="warning")
    return []


def add_manual_acestream_history(ace_hash, title="", hash_type="id"):
    try:
        data_dir = compat.addon_profile_dir()
        history_file = os.path.join(data_dir, "acestream_history.json")
        items = []
        if os.path.exists(history_file):
            try:
                with open(history_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, list):
                        items = loaded
            except Exception:
                items = []

        clean_hash = ace_hash.lower().strip()
        items = [it for it in items if it.get("hash", "").lower() != clean_hash]
        new_item = {
            "hash": clean_hash,
            "hash_type": hash_type or "id",
            "title": title or f"Hash {clean_hash[:8]}...{clean_hash[-6:]}",
            "timestamp": time.time(),
        }
        items.insert(0, new_item)
        items = items[:2]

        with open(history_file, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2, ensure_ascii=False)
    except Exception as e:
        log(f"Error saving acestream history: {e}", level="warning")


def is_vpn_supported():
    return shutil.which("connmanctl") is not None and os.path.exists("/storage/.config/wireguard")


def is_vpn_connected():
    try:
        out = subprocess.check_output(["ip", "route"], timeout=1).decode("utf-8")
        return any(line.startswith("default") and "wg0" in line for line in out.splitlines())
    except Exception:
        return False


def vpn_toggle(router):
    if not is_vpn_supported():
        ui.show_notification("VPN no disponible en este dispositivo.")
        return

    def _get_active_vpn_service():
        try:
            out = subprocess.check_output(["connmanctl", "services"], timeout=3).decode("utf-8")
            for line in out.splitlines():
                if "vpn_" in line:
                    return line.strip().split()[-1]
        except Exception:
            pass
        return None

    vpn_on = is_vpn_connected()
    if vpn_on:
        confirmed = ui.show_yesno(
            "Control VPN Surfshark",
            "¿Deseas DESCONECTAR la VPN de Surfshark?\n\n(Se utilizará la conexión directa de tu fibra para máxima velocidad)",
        )
        if confirmed:
            ui.show_notification("Desconectando VPN...", time=2000)
            try:
                with open("/storage/.config/vpn_manual_off", "w") as f:
                    f.write("1\n")
                vpn_svc = _get_active_vpn_service()
                if vpn_svc:
                    subprocess.run(["connmanctl", "disconnect", vpn_svc], timeout=5)
                try:
                    subprocess.run(["ip", "route", "add", "default", "via", "192.168.1.1"], timeout=2)
                except Exception:
                    pass
                compat.wait_for_abort(1.5)
                ip = "Fibra Directa"
                try:
                    with urllib.request.urlopen("https://api.ipify.org", timeout=2) as resp:
                        ip = resp.read().decode().strip()
                except Exception:
                    pass
                xbmcgui.Dialog().ok(
                    "VPN Desconectada",
                    f"La VPN de Surfshark ha sido DESCONECTADA.\n\n"
                    f"Ahora estás navegando directo con tu operadora.\n"
                    f"• IP Pública Actual: {ip}\n"
                    f"• Modo: Máxima velocidad P2P (Puertos abiertos)",
                )
            except Exception as e:
                log(f"Error disconnecting VPN: {e}", level="error")
                ui.show_notification(sanitize_user_error(e, "Error al desconectar VPN."))
    else:
        confirmed = ui.show_yesno(
            "Control VPN Surfshark",
            "¿Deseas CONECTAR la VPN de Surfshark?\n\n(Servidor: Países Bajos WireGuard)",
        )
        if confirmed:
            try:
                if os.path.exists("/storage/.config/vpn_manual_off"):
                    try:
                        os.remove("/storage/.config/vpn_manual_off")
                    except Exception:
                        pass
                ui.show_notification("Conectando a Surfshark...", time=2500)
                vpn_svc = _get_active_vpn_service()
                if vpn_svc:
                    subprocess.run(["connmanctl", "connect", vpn_svc], timeout=8)
                compat.wait_for_abort(2.0)
                if is_vpn_connected():
                    ip = "Surfshark Protegida"
                    try:
                        with urllib.request.urlopen("https://api.ipify.org", timeout=2) as resp:
                            ip = resp.read().decode().strip()
                    except Exception:
                        pass
                    xbmcgui.Dialog().ok(
                        "VPN Conectada",
                        f"La VPN de Surfshark ha sido CONECTADA con éxito.\n\n"
                        f"Tu tráfico está cifrado y protegido.\n"
                        f"• IP Pública VPN: {ip}\n"
                        f"• Servidor: Países Bajos (WireGuard)",
                    )
                else:
                    ui.show_notification("No se pudo conectar a la VPN", time=3000)
            except Exception as e:
                log(f"Error connecting VPN: {e}", level="error")
                ui.show_notification(sanitize_user_error(e, "Error al conectar VPN."))

    compat.wait_for_abort(0.5)
    xbmc.executebuiltin("Container.Refresh")


def acestream(router):
    try:
        ui.add_directory_item(
            handle=router.handle,
            label="[B][COLOR gold]Agenda Deportiva de Hoy (Directos)[/COLOR][/B]",
            action="acestream_agenda",
            base_url=router.base_url,
            icon="DefaultPVRTVChannels.png",
        )
        ui.add_directory_item(
            handle=router.handle,
            label="[B][COLOR lightgreen]Tendencias y Canales en Directo[/COLOR][/B]",
            action="acestream_trends",
            base_url=router.base_url,
            icon="DefaultPVRTVChannels.png",
        )
        ui.add_directory_item(
            handle=router.handle,
            label="[B][COLOR yellow]Buscar canal o evento AceStream[/COLOR][/B]",
            action="acestream_search",
            base_url=router.base_url,
            icon="DefaultAddonsSearch.png",
        )
        ui.add_directory_item(
            handle=router.handle,
            label="[COLOR yellow]Pegar hash o enlace AceStream[/COLOR]",
            action="acestream_manual",
            base_url=router.base_url,
            icon="DefaultNetwork.png",
            is_folder=False,
            is_playable=False,
        )
        ui.add_directory_item(
            handle=router.handle,
            label="[COLOR cyan]Enviar hash AceStream desde el movil (QR)[/COLOR]",
            action="acestream_manual_qr",
            base_url=router.base_url,
            icon="DefaultNetwork.png",
            is_folder=False,
            is_playable=False,
        )
        for item in get_manual_acestream_history():
            h_hash = item.get("hash", "")
            short_hash = f"{h_hash[:8]}...{h_hash[-6:]}"
            context_menu = [
                ("Borrar este hash del historial", f"RunPlugin({router.base_url}?action=acestream_clear_history&ace_hash={h_hash})"),
                ("Vaciar historial completo", f"RunPlugin({router.base_url}?action=acestream_clear_history)"),
            ]
            ui.add_directory_item(
                handle=router.handle,
                label=f"[COLOR orange]Historial: {short_hash}[/COLOR]",
                action="acestream_play",
                base_url=router.base_url,
                ace_hash=h_hash,
                hash_type=item.get("hash_type", "id"),
                title=f"Historial ({short_hash})",
                manual="1",
                icon="DefaultVideo.png",
                is_folder=False,
                context_menu=context_menu,
            )

        ui.add_directory_item(
            handle=router.handle,
            label="[B][COLOR lightblue]Canales Tradicionales (Lista IPFS / M3U)[/COLOR][/B]",
            action="acestream_traditional",
            base_url=router.base_url,
            icon="DefaultFolder.png",
        )
        ui.add_directory_item(
            handle=router.handle,
            label="[COLOR cyan]Refrescar lista y agenda deportiva[/COLOR]",
            action="acestream_refresh",
            base_url=router.base_url,
            icon="DefaultAddonProgram.png",
            is_folder=False,
            is_playable=False,
        )

        if is_vpn_supported():
            vpn_on = is_vpn_connected()
            vpn_label = (
                "[COLOR lightgreen]VPN Surfshark: CONECTADA (NL)[/COLOR]"
                if vpn_on
                else "[COLOR red]VPN Surfshark: DESCONECTADA (Pulsar para activar)[/COLOR]"
            )
            ui.add_directory_item(
                handle=router.handle,
                label=vpn_label,
                action="vpn_toggle",
                base_url=router.base_url,
                icon="DefaultNetwork.png",
            )

        ui.end_directory(router.handle, cache_to_disc=False)
    except Exception as e:
        log(f"AceStream error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error abriendo AceStream."))
        ui.end_directory(router.handle)


def _render_acestream_channel_list(router, channels, ace_client, show_country=True, show_category=True):
    health = {}
    try:
        health = ace_client.check_channels_health(channels)
    except Exception as e:
        log(f"AceStream health check error: {e}", level="debug")

    for ch in channels:
        title = ch.get("title", "Canal")
        ace_hash = ch.get("hash", "")
        country = ch.get("country", "")
        category = ch.get("category", "")
        dot = _health_dot(health.get(ace_hash))
        meta_parts = []
        if show_country and country:
            meta_parts.append(country)
        if show_category and category:
            meta_parts.append(category)
        meta_tag = f" [COLOR skyblue][{' | '.join(meta_parts)}][/COLOR]" if meta_parts else ""
        label = f"{dot}[B]{title}[/B]{meta_tag}"

        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action="acestream_play",
            base_url=router.base_url,
            poster=ch.get("logo", ""),
            ace_hash=ace_hash,
            hash_type=ch.get("hash_type", "id"),
            title=title,
            is_folder=False,
            icon="DefaultPVRTVChannels.png",
        )


def acestream_traditional(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_catalog import (
            enrich_channel,
            get_categories,
            get_countries,
        )

        ace = AceStreamClient()
        channels = router.cache.get("acestream:channels")
        if not channels:
            ui.show_notification("Cargando canales AceStream...", time=2500)
            channels = ace.fetch_channels()

        if not channels:
            ui.show_notification("No se pudo cargar la lista tradicional.")
            ui.end_directory(router.handle)
            return

        channels = [enrich_channel(ch) for ch in channels]
        countries = get_countries(channels)
        categories = get_categories(channels)
        total = len(channels)

        ui.add_directory_item(
            handle=router.handle,
            label="[B][COLOR yellow]Buscar canal en esta lista[/COLOR][/B]",
            action="acestream_search",
            base_url=router.base_url,
            icon="DefaultAddonsSearch.png",
        )

        es_entry = next((c for c in countries if c["name"] == "Espana"), None)
        if es_entry:
            ui.add_directory_item(
                handle=router.handle,
                label=f"[B][COLOR lightgreen]Espana ({es_entry['count']})[/COLOR][/B]",
                action="acestream_country",
                base_url=router.base_url,
                country="Espana",
                icon="DefaultCountry.png",
            )

        sports_entry = next((c for c in categories if c["name"] == "Deportes"), None)
        if sports_entry:
            ui.add_directory_item(
                handle=router.handle,
                label=f"[B][COLOR gold]Deportes ({sports_entry['count']})[/COLOR][/B]",
                action="acestream_category",
                base_url=router.base_url,
                category="Deportes",
                icon="DefaultPVRTVChannels.png",
            )

        ui.add_directory_item(
            handle=router.handle,
            label=f"[B][COLOR deepskyblue]Explorar por Pais ({len(countries)} paises)[/COLOR][/B]",
            action="acestream_countries",
            base_url=router.base_url,
            icon="DefaultCountry.png",
        )
        ui.add_directory_item(
            handle=router.handle,
            label=f"[B][COLOR lightblue]Explorar por Categoria ({len(categories)} categorias)[/COLOR][/B]",
            action="acestream_categories",
            base_url=router.base_url,
            icon="DefaultGenre.png",
        )
        ui.add_directory_item(
            handle=router.handle,
            label=f"Todos los canales ({total})",
            action="acestream_all",
            base_url=router.base_url,
            icon="DefaultFolder.png",
        )

        ui.end_directory(router.handle)
    except Exception as e:
        log(f"AceStream traditional error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error cargando lista tradicional."))
        ui.end_directory(router.handle)


def acestream_countries(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_catalog import enrich_channel, get_countries

        channels = [enrich_channel(ch) for ch in AceStreamClient().fetch_channels()]
        if not channels:
            ui.show_notification("No hay canales disponibles.")
            ui.end_directory(router.handle)
            return

        ui.add_directory_item(
            handle=router.handle,
            label="[COLOR yellow]Buscar en todos los paises[/COLOR]",
            action="acestream_search",
            base_url=router.base_url,
            icon="DefaultAddonsSearch.png",
        )

        for entry in get_countries(channels):
            name = entry["name"]
            count = entry["count"]
            label = f"[B][COLOR lightgreen]{name} ({count})[/COLOR][/B]" if name == "Espana" else f"{name} ({count})"
            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_country",
                base_url=router.base_url,
                country=name,
                icon="DefaultCountry.png",
            )

        ui.end_directory(router.handle)
    except Exception as e:
        log(f"AceStream countries error: {e}", level="error")
        ui.show_notification("Error cargando paises.")
        ui.end_directory(router.handle)


def acestream_country(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_catalog import (
            enrich_channel,
            filter_and_rank_channels,
            get_categories,
        )

        country = router.params.get("country", "")
        show_all = router.params.get("show_all") == "1"
        ace = AceStreamClient()
        channels = [enrich_channel(ch) for ch in ace.fetch_channels()]
        country_channels = filter_and_rank_channels(channels, country=country)

        if not country_channels:
            ui.show_notification(f"No hay canales en {country}.")
            ui.end_directory(router.handle)
            return

        ui.add_directory_item(
            handle=router.handle,
            label=f"[COLOR yellow]Buscar en {country}[/COLOR]",
            action="acestream_search",
            base_url=router.base_url,
            country=country,
            icon="DefaultAddonsSearch.png",
        )

        cats = get_categories(country_channels)
        if not show_all and len(country_channels) > 20 and len(cats) > 1:
            ui.add_directory_item(
                handle=router.handle,
                label=f"[B]Ver todos de {country} ({len(country_channels)})[/B]",
                action="acestream_country",
                base_url=router.base_url,
                country=country,
                show_all="1",
                icon="DefaultPVRTVChannels.png",
            )
            for cat in cats:
                ui.add_directory_item(
                    handle=router.handle,
                    label=f"{cat['name']} ({cat['count']})",
                    action="acestream_category",
                    base_url=router.base_url,
                    country=country,
                    category=cat["name"],
                    icon=cat.get("icon", "DefaultGenre.png"),
                )
            ui.end_directory(router.handle)
            return

        _render_acestream_channel_list(router, country_channels, ace, show_country=False, show_category=True)
        ui.end_directory(router.handle, content_type="videos")
    except Exception as e:
        log(f"AceStream country error: {e}", level="error")
        ui.show_notification("Error cargando pais.")
        ui.end_directory(router.handle)


def acestream_categories(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_catalog import enrich_channel, get_categories

        channels = [enrich_channel(ch) for ch in AceStreamClient().fetch_channels()]
        if not channels:
            ui.show_notification("No hay canales disponibles.")
            ui.end_directory(router.handle)
            return

        ui.add_directory_item(
            handle=router.handle,
            label="[COLOR yellow]Buscar en todas las categorias[/COLOR]",
            action="acestream_search",
            base_url=router.base_url,
            icon="DefaultAddonsSearch.png",
        )

        for cat in get_categories(channels):
            name = cat["name"]
            count = cat["count"]
            label = f"[B][COLOR gold]{name} ({count})[/COLOR][/B]" if name == "Deportes" else f"{name} ({count})"
            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_category",
                base_url=router.base_url,
                category=name,
                icon=cat.get("icon", "DefaultGenre.png"),
            )

        ui.end_directory(router.handle)
    except Exception as e:
        log(f"AceStream categories error: {e}", level="error")
        ui.show_notification("Error cargando categorias.")
        ui.end_directory(router.handle)


def acestream_category_countries(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_catalog import (
            enrich_channel,
            filter_and_rank_channels,
            get_countries,
        )

        category = router.params.get("category", "")
        channels = [enrich_channel(ch) for ch in AceStreamClient().fetch_channels()]
        cat_channels = filter_and_rank_channels(channels, category=category)

        if not cat_channels:
            ui.show_notification(f"No hay canales en {category}.")
            ui.end_directory(router.handle)
            return

        for entry in get_countries(cat_channels):
            name = entry["name"]
            count = entry["count"]
            label = f"[B][COLOR lightgreen]{name} ({count})[/COLOR][/B]" if name == "Espana" else f"{name} ({count})"
            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_category",
                base_url=router.base_url,
                country=name,
                category=category,
                icon="DefaultCountry.png",
            )

        ui.end_directory(router.handle)
    except Exception as e:
        log(f"AceStream category countries error: {e}", level="error")
        ui.show_notification("Error filtrando por pais.")
        ui.end_directory(router.handle)


def acestream_category(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_catalog import (
            enrich_channel,
            filter_and_rank_channels,
            get_countries,
        )

        category = router.params.get("category", "")
        country = router.params.get("country", "")
        ace = AceStreamClient()
        channels = [enrich_channel(ch) for ch in ace.fetch_channels()]
        filtered = filter_and_rank_channels(channels, country=country, category=category)

        if not filtered:
            ui.show_notification(f"No hay canales en {category}.")
            ui.end_directory(router.handle)
            return

        scope = f"{country} - {category}" if country else category
        ui.add_directory_item(
            handle=router.handle,
            label=f"[COLOR yellow]Buscar en {scope}[/COLOR]",
            action="acestream_search",
            base_url=router.base_url,
            country=country,
            category=category,
            icon="DefaultAddonsSearch.png",
        )

        if not country and len(filtered) > 20 and len(get_countries(filtered)) > 1:
            ui.add_directory_item(
                handle=router.handle,
                label=f"[COLOR deepskyblue]Filtrar {category} por Pais[/COLOR]",
                action="acestream_category_countries",
                base_url=router.base_url,
                category=category,
                icon="DefaultCountry.png",
            )

        _render_acestream_channel_list(router, filtered, ace, show_country=not bool(country), show_category=False)
        ui.end_directory(router.handle, content_type="videos")
    except Exception as e:
        log(f"AceStream category error: {e}", level="error")
        ui.show_notification("Error cargando categoria.")
        ui.end_directory(router.handle)


def _health_dot(status):
    if status == "online":
        return "[COLOR lightgreen]●[/COLOR] "
    if status == "offline":
        return "[COLOR red]●[/COLOR] "
    return ""


def acestream_group(router):
    try:
        from resources.lib.acestream import AceStreamClient
        ace = AceStreamClient()
        group_name = router.params.get("group_name", "")

        channels = ace.fetch_channels()
        group_channels = ace.get_channels_by_group(group_name, channels)

        if not group_channels:
            ui.show_notification(f"No hay canales en {group_name}.")
            ui.end_directory(router.handle)
            return

        health = ace.check_channels_health(group_channels)

        for ch in group_channels:
            title = ch.get("title", "Canal")
            ace_hash = ch.get("hash", "")
            dot = _health_dot(health.get(ace_hash))
            ui.add_directory_item(
                handle=router.handle,
                label=f"{dot}{title}",
                action="acestream_play",
                base_url=router.base_url,
                poster=ch.get("logo", ""),
                ace_hash=ace_hash,
                hash_type=ch.get("hash_type", "id"),
                title=title,
                is_folder=False,
                icon="DefaultPVRTVChannels.png",
            )

        ui.end_directory(router.handle, content_type="videos")
    except Exception as e:
        log(f"AceStream group error: {e}", level="error")
        ui.show_notification("Error cargando grupo.")
        ui.end_directory(router.handle)


def acestream_all(router):
    try:
        from resources.lib.acestream import AceStreamClient
        ace = AceStreamClient()
        channels = ace.fetch_channels()

        if not channels:
            ui.show_notification("No hay canales.")
            ui.end_directory(router.handle)
            return

        health = ace.check_channels_health(channels)

        for ch in channels:
            title = ch.get("title", "Canal")
            ace_hash = ch.get("hash", "")
            group = ch.get("group", "")
            dot = _health_dot(health.get(ace_hash))
            label = f"{dot}[{group}] {title}" if group else f"{dot}{title}"

            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_play",
                base_url=router.base_url,
                poster=ch.get("logo", ""),
                ace_hash=ace_hash,
                hash_type=ch.get("hash_type", "id"),
                title=title,
                is_folder=False,
                icon="DefaultPVRTVChannels.png",
            )

        ui.end_directory(router.handle, content_type="videos")
    except Exception as e:
        log(f"AceStream all error: {e}", level="error")
        ui.show_notification("Error cargando canales.")
        ui.end_directory(router.handle)


def acestream_agenda(router):
    try:
        from resources.lib.sports_agenda import SportsAgendaClient
        force_refresh = bool(router.params.get("refresh") == "1")
        client = SportsAgendaClient()
        events = client.fetch_today_events(force_refresh=force_refresh)

        if not events:
            ui.show_notification("No se pudo cargar la agenda deportiva.")
            ui.end_directory(router.handle)
            return

        ui.add_directory_item(
            handle=router.handle,
            label="[COLOR cyan]Actualizar agenda deportiva[/COLOR]",
            action="acestream_agenda",
            base_url=router.base_url,
            refresh="1",
            icon="DefaultAddonProgram.png",
            is_folder=True,
        )
        ui.add_directory_item(
            handle=router.handle,
            label=f"[B][COLOR gold]Todos los Eventos de Hoy ({len(events)})[/COLOR][/B]",
            action="acestream_agenda_list",
            base_url=router.base_url,
            sport="all",
            icon="DefaultPVRTVChannels.png",
            is_folder=True,
        )

        for sport, count in client.get_categories(events):
            if sport == "Fútbol":
                label = f"[B][COLOR lightgreen]{sport} ({count})[/COLOR][/B]"
            elif sport == "Baloncesto":
                label = f"[B][COLOR orange]{sport} / NBA ({count})[/COLOR][/B]"
            elif sport in ("Automovilismo", "Motociclismo"):
                label = f"[B][COLOR deepskyblue]Motor: {sport} ({count})[/COLOR][/B]"
            elif sport in ("Tenis", "Pádel"):
                label = f"[B][COLOR yellow]{sport} ({count})[/COLOR][/B]"
            else:
                label = f"{sport} ({count})"

            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_agenda_list",
                base_url=router.base_url,
                sport=sport,
                icon="DefaultPVRTVChannels.png",
                is_folder=True,
            )

        ui.end_directory(router.handle)
    except Exception as e:
        log(f"Sports agenda category error: {e}", level="error")
        ui.show_notification("Error al cargar la agenda deportiva.")
        ui.end_directory(router.handle)


def acestream_agenda_list(router):
    try:
        from resources.lib.sports_agenda import SportsAgendaClient
        sport = router.params.get("sport", "all")
        client = SportsAgendaClient()
        events = client.get_events_by_sport(sport)

        if not events:
            ui.show_notification("No hay eventos disponibles para esta categoría.")
            ui.end_directory(router.handle)
            return

        for ev in events:
            time_str = ev.get("time", "")
            comp = ev.get("competition", "")
            title = ev.get("title", "")
            home = ev.get("home", "")
            away = ev.get("away", "")
            channels = ev.get("channels", [])
            channels_str = ", ".join(channels[:3]) if channels else "Sin canal asignado"

            status, tag_info = client.get_event_status(time_str)
            if status == "LIVE":
                dot = "[COLOR lightgreen]● [/COLOR]"
                st_tag = f"[COLOR orange][DIRECTO {tag_info}][/COLOR]"
            elif status == "NEXT":
                dot = "[COLOR yellow]○ [/COLOR]"
                st_tag = f"[COLOR skyblue][{time_str}][/COLOR]"
            else:
                dot = ""
                st_tag = f"[COLOR grey][{time_str}][/COLOR]"

            label = f"{dot}{st_tag} [COLOR yellow][{comp}][/COLOR] [B]{title}[/B] — [COLOR lightgrey]{channels_str}[/COLOR]"
            plot = f"Competición: {comp}\nEvento: {title}\nHora: {time_str}\nCanales TV: {', '.join(channels)}"

            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_agenda_event",
                base_url=router.base_url,
                event_title=title,
                home=home,
                away=away,
                competition=comp,
                channels=",".join(channels),
                plot=plot,
                icon="DefaultPVRTVChannels.png",
                is_folder=True,
            )

        ui.end_directory(router.handle)
    except Exception as e:
        log(f"Sports agenda list error: {e}", level="error")
        ui.show_notification("Error al mostrar eventos.")
        ui.end_directory(router.handle)


def acestream_agenda_event(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_search import AceStreamSearchClient

        event_title = router.params.get("event_title", "")
        home = router.params.get("home", "")
        away = router.params.get("away", "")
        comp = router.params.get("competition", "")
        channels_raw = router.params.get("channels", "")
        channel_names = [c.strip() for c in channels_raw.split(",") if c.strip()]

        ui.show_notification(f"Buscando directos: {event_title}...", time=2500)

        search_client = AceStreamSearchClient()
        streams = []
        seen_hashes = set()

        queries = []
        if home and len(home) >= 3:
            queries.append(home)
        if away and len(away) >= 3 and away != home:
            queries.append(away)
        for ch in channel_names[:3]:
            clean_ch = re.sub(r"\(.*?\)", "", ch).strip()
            if clean_ch and len(clean_ch) >= 3 and clean_ch not in queries:
                queries.append(clean_ch)

        for q in queries:
            for s in search_client.search(q):
                h = s.get("hash", "").lower()
                if h and h not in seen_hashes:
                    seen_hashes.add(h)
                    streams.append(s)

        if not streams:
            ui.show_notification("No se encontraron emisiones directas activas con ese nombre.")
            for ch in channel_names:
                clean_ch = re.sub(r"\(.*?\)", "", ch).strip()
                ui.add_directory_item(
                    handle=router.handle,
                    label=f"[B][COLOR yellow]Buscar canal de emisión: '{clean_ch}'[/COLOR][/B]",
                    action="acestream_search",
                    base_url=router.base_url,
                    query=clean_ch,
                    icon="DefaultAddonsSearch.png",
                    is_folder=True,
                )
            ui.end_directory(router.handle)
            return

        health = {}
        try:
            health = AceStreamClient().check_channels_health(streams)
        except Exception as e:
            log(f"Agenda event health check error: {e}", level="debug")

        for s in streams:
            ace_hash = s.get("hash", "")
            title = s.get("title", event_title)
            source = s.get("source", "")
            ups = s.get("ups", 0)
            downs = s.get("downs", 0)

            status = health.get(ace_hash)
            dot = "[COLOR lightgreen]● [/COLOR]" if status == "online" else ("[COLOR red]○ [/COLOR]" if status == "offline" else "")
            karma = f" [COLOR lightgreen]+{ups}[/COLOR]/[COLOR red]-{downs}[/COLOR]" if (ups or downs) else ""
            src_tag = f" [COLOR grey][{source}][/COLOR]" if source else ""

            label = f"{dot}[B]{title}[/B]{karma}{src_tag}"
            plot = f"Evento: {event_title}\nCompetición: {comp}\nCanales TV previstos: {', '.join(channel_names)}"

            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_play",
                base_url=router.base_url,
                ace_hash=ace_hash,
                hash_type=s.get("hash_type", "id"),
                title=title,
                plot=plot,
                is_folder=False,
                icon="DefaultPVRTVChannels.png",
            )

        ui.end_directory(router.handle, content_type="videos")
    except Exception as e:
        log(f"Agenda event resolution error: {e}", level="error")
        ui.show_notification("Error al resolver evento.")
        ui.end_directory(router.handle)


def acestream_trends(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_search import AceStreamSearchClient

        force_refresh = bool(router.params.get("refresh") == "1")
        cached_trends = router.cache.get("acestream:trends:sports")
        if not cached_trends or force_refresh:
            ui.show_notification("Cargando tendencias deportivas...", time=2000)

        channels = AceStreamSearchClient().get_trending_sports(force_refresh=force_refresh)
        if not channels:
            ui.show_notification("No se encontraron tendencias deportivas activas.")
            ui.end_directory(router.handle)
            return

        ui.add_directory_item(
            handle=router.handle,
            label="[COLOR cyan]Actualizar tendencias en directo[/COLOR]",
            action="acestream_trends",
            base_url=router.base_url,
            refresh="1",
            icon="DefaultAddonProgram.png",
            is_folder=True,
        )

        agenda_client = None
        today_events = []
        try:
            from resources.lib.sports_agenda import SportsAgendaClient
            agenda_client = SportsAgendaClient()
            today_events = agenda_client.fetch_today_events()
        except Exception as e:
            log(f"Trends sports agenda enrichment error: {e}", level="debug")

        health = {}
        try:
            health = AceStreamClient().check_channels_health(channels)
        except Exception as e:
            log(f"Trends health check error: {e}", level="debug")

        for ch in channels:
            ace_hash = ch.get("hash", "")
            title = ch.get("title", "Canal")
            source = ch.get("source", "")
            ups = ch.get("ups", 0)
            downs = ch.get("downs", 0)

            status = health.get(ace_hash)
            dot = "[COLOR lightgreen]● [/COLOR]" if status == "online" else ("[COLOR red]○ [/COLOR]" if status == "offline" else "")
            karma = f" [COLOR lightgreen]+{ups}[/COLOR]/[COLOR red]-{downs}[/COLOR]" if (ups or downs) else ""

            event_tag = ""
            plot = ""
            if agenda_client and today_events:
                match_info = agenda_client.find_event_for_channel(title, today_events)
                if match_info:
                    ev = match_info["event"]
                    st = match_info["status"]
                    if st == "LIVE":
                        event_tag = f" [COLOR orange][DIRECTO: {ev['title']}][/COLOR]"
                    elif st == "NEXT":
                        event_tag = f" [COLOR skyblue][{ev['time']} {ev['title']}][/COLOR]"
                    plot = f"Competición: {ev.get('competition')}\nEvento: {ev.get('title')}\nHora: {ev.get('time')}\nCanales TV: {', '.join(ev.get('channels', []))}"

            src_tag = f" [COLOR grey][{source}][/COLOR]" if source else ""
            label = f"{dot}[B]{title}[/B]{karma}{event_tag}{src_tag}"

            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_play",
                base_url=router.base_url,
                ace_hash=ace_hash,
                hash_type=ch.get("hash_type", "id"),
                title=title,
                plot=plot,
                is_folder=False,
                icon="DefaultPVRTVChannels.png",
            )

        ui.end_directory(router.handle, content_type="videos")
    except Exception as e:
        log(f"AceStream trends error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error cargando tendencias."))
        ui.end_directory(router.handle)


def acestream_search(router):
    try:
        from resources.lib.acestream import AceStreamClient
        from resources.lib.acestream_catalog import enrich_channel, filter_and_rank_channels
        from resources.lib.acestream_search import AceStreamSearchClient

        country = router.params.get("country", "").strip()
        category = router.params.get("category", "").strip()
        scope_parts = [p for p in (country, category) if p]
        scope_label = " / ".join(scope_parts)

        query = router.params.get("query", "").strip()
        if not query:
            prompt = f"Buscar en {scope_label}" if scope_label else "Buscar canal o evento (ej: LaLiga, DAZN, F1, Movistar...)"
            query = ui.show_input(prompt)
            if not query:
                ui.end_directory(router.handle, succeeded=False)
                return

        force_refresh = bool(router.params.get("refresh") == "1")
        cached_search = router.cache.get(f"acestream:search:{query.lower()}")
        if not cached_search or force_refresh:
            ui.show_notification(f"Buscando: {query}...", time=2000)

        channels = AceStreamSearchClient().search(query, force_refresh=force_refresh)
        channels = [enrich_channel(ch) for ch in channels]
        if country or category:
            channels = filter_and_rank_channels(channels, country=country, category=category, query=query)

        if not channels:
            msg = f"Sin resultados para '{query}' en {scope_label}." if scope_label else "No se encontraron emisiones activas para esa busqueda."
            ui.show_notification(msg)
            ui.end_directory(router.handle)
            return

        new_search_label = (
            f"[COLOR yellow]Nueva busqueda en {scope_label} (Actual: {query})[/COLOR]"
            if scope_label
            else f"[COLOR yellow]Nueva busqueda (Actual: {query})[/COLOR]"
        )
        ui.add_directory_item(
            handle=router.handle,
            label=new_search_label,
            action="acestream_search",
            base_url=router.base_url,
            country=country,
            category=category,
            icon="DefaultAddonsSearch.png",
            is_folder=True,
        )

        health = {}
        try:
            health = AceStreamClient().check_channels_health(channels)
        except Exception as e:
            log(f"Search health check error: {e}", level="debug")

        for ch in channels:
            ace_hash = ch.get("hash", "")
            title = ch.get("title", "Canal")
            source = ch.get("source", "")
            ch_country = ch.get("country", "")
            ch_cat = ch.get("category", "")
            ups = ch.get("ups", 0)
            downs = ch.get("downs", 0)

            status = health.get(ace_hash)
            dot = "[COLOR lightgreen]● [/COLOR]" if status == "online" else ("[COLOR red]○ [/COLOR]" if status == "offline" else "")
            karma = f" [COLOR lightgreen]+{ups}[/COLOR]/[COLOR red]-{downs}[/COLOR]" if (ups or downs) else ""
            meta_parts = [p for p in (ch_country, ch_cat) if p]
            meta_tag = f" [COLOR skyblue][{' | '.join(meta_parts)}][/COLOR]" if meta_parts else ""
            src_tag = f" [COLOR grey][{source}][/COLOR]" if source else ""
            label = f"{dot}[B]{title}[/B]{meta_tag}{karma}{src_tag}"

            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="acestream_play",
                base_url=router.base_url,
                ace_hash=ace_hash,
                hash_type=ch.get("hash_type", "id"),
                title=title,
                is_folder=False,
                icon="DefaultPVRTVChannels.png",
            )

        ui.end_directory(router.handle, content_type="videos")
    except Exception as e:
        log(f"AceStream search error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error en la busqueda AceStream."))
        ui.end_directory(router.handle)


def _deliver_acestream_item(target_url, title, handle):
    li = xbmcgui.ListItem(label=clean_text(title), path=target_url)
    compat.set_video_info(li, {"title": clean_text(title), "mediatype": "video"})
    li.setMimeType("video/mp2t")
    li.setContentLookup(False)
    li.setProperty("IsPlayable", "true")
    li.setProperty("IsLive", "true")
    li.setProperty("http-reconnect", "true")
    if handle and handle > 0:
        xbmcplugin.setResolvedUrl(handle, True, li)
    else:
        xbmc.Player().play(target_url, li)


def _rewrite_aceweb_host(url_str, configured_host):
    """Rewrite loopback host returned by a remote AceStream engine to configured_host."""
    if not url_str or not configured_host:
        return url_str
    clean_host = configured_host.strip()
    if clean_host in ("127.0.0.1", "localhost"):
        return url_str
    return re.sub(r"^(https?://)(127\.0\.0\.1|localhost)(?=[:/])", rf"\g<1>{clean_host}", url_str)


def play_acestream_hash(router, ace_hash, title="AceStream", handle=None, hash_type="id"):
    if handle is None:
        handle = router.handle

    try:
        from resources.lib.acestream import AceStreamClient
        configured_engine = Config.acestream_engine()
        engine = AceStreamClient.resolve_effective_engine(configured_engine)
        param_name = "infohash" if str(hash_type).lower() == "infohash" else "id"
        log(f"AceStream play requested: title={title}, configured={configured_engine}, effective={engine}, type={param_name}", level="info")

        if engine == "Horus" and not compat.is_addon_enabled("script.module.horus"):
            from resources.lib.dependencies import prompt_install_horus
            if not prompt_install_horus():
                if handle and handle > 0:
                    xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                return
        elif engine == "Elementum" and not compat.is_addon_enabled("plugin.video.elementum"):
            from resources.lib.dependencies import prompt_install_elementum
            if not prompt_install_elementum():
                if handle and handle > 0:
                    xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                return
        elif engine == "Plexus" and not compat.is_addon_enabled("program.plexus"):
            ui.show_notification("Plexus no esta instalado. Usa Auto, AceWeb o Horus en Ajustes.")
            if handle and handle > 0:
                xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
            return

        play_url = AceStreamClient.build_play_url(ace_hash, title, engine=engine, hash_type=hash_type)

        # Clear any stale VOD playback context so live AceStream stops never trigger VOD resume/reopen
        try:
            router.cache.delete("_playback_context")
        except Exception:
            pass

        if play_url.startswith("plugin://"):
            if handle and handle > 0:
                xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
            xbmc.executebuiltin(f'PlayMedia("{play_url}")')
            return

        if play_url.startswith("acestream://"):
            try:
                if xbmc.getCondVisibility("System.Platform.Android"):
                    if handle and handle > 0:
                        xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                    intent_url = (
                        "StartAndroidActivity(org.acestream.media,"
                        "android.intent.action.VIEW,,"
                        f"acestream://{ace_hash})"
                    )
                    xbmc.executebuiltin(intent_url)
                    return
            except Exception:
                pass
            li = xbmcgui.ListItem(label=clean_text(title), path=play_url)
            compat.set_video_info(li, {"title": clean_text(title), "mediatype": "video"})
            li.setProperty("IsPlayable", "true")
            if handle and handle > 0:
                xbmcplugin.setResolvedUrl(handle, True, li)
            else:
                xbmc.Player().play(play_url, li)
            return

        if play_url.startswith("http"):
            if engine == "AceWeb":
                host = Config.acestream_engine_host() or "127.0.0.1"
                port = Config.acestream_engine_port()
                api_url = f"http://{host}:{port}/ace/getstream?{param_name}={ace_hash}&format=json"
                playback_url = None
                stat_url = None
                command_url = None

                dp = xbmcgui.DialogProgress()
                dp.create("AceStream P2P", f"Conectando: {title[:28]}...\nPreparando motor AceStream...")

                prev_cmd = router.cache.get("acestream:last_command_url")
                if prev_cmd:
                    try:
                        urllib.request.urlopen(f"{prev_cmd}?method=stop", timeout=1.0)
                    except Exception:
                        pass
                    router.cache.delete("acestream:last_command_url")

                if dp.iscanceled():
                    dp.close()
                    if handle and handle > 0:
                        xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                    return

                dp.update(10, f"Conectando: {title[:28]}...\nSolicitando emision al motor AceStream...")

                try:
                    req = urllib.request.Request(api_url, headers={"User-Agent": "plugin.video.stremio4kodi"})
                    with urllib.request.urlopen(req, timeout=8) as response:
                        if response.status == 200:
                            data = json.loads(response.read().decode("utf-8"))
                            err = data.get("error")
                            if err:
                                dp.close()
                                log(f"AceStream engine error: {err}", level="error")
                                ui.show_notification(f"AceStream: {err}")
                                if handle and handle > 0:
                                    xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                                return
                            resp_obj = data.get("response") or {}
                            playback_url = _rewrite_aceweb_host(resp_obj.get("playback_url"), host)
                            stat_url = _rewrite_aceweb_host(resp_obj.get("stat_url"), host)
                            command_url = _rewrite_aceweb_host(resp_obj.get("command_url"), host)
                            if command_url:
                                router.cache.set("acestream:last_command_url", command_url, ttl=3600)
                except Exception as ex:
                    log(f"AceStream JSON endpoint failed ({ex}), checking engine availability", level="warning")
                    if not AceStreamClient.is_aceweb_alive(host=host, port=port, timeout=1.0):
                        dp.close()
                        ui.show_notification(f"Motor AceStream no responde en {host}:{port}")
                        if handle and handle > 0:
                            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                        return

                if stat_url and playback_url:
                    start_t = time.time()
                    ready = False
                    while not dp.iscanceled() and (time.time() - start_t) < 45:
                        try:
                            sreq = urllib.request.Request(stat_url, headers={"User-Agent": "plugin.video.stremio4kodi"})
                            with urllib.request.urlopen(sreq, timeout=2.5) as sresp:
                                sdata = json.loads(sresp.read().decode("utf-8")).get("response", {})
                            st = sdata.get("status")
                            prog = int(sdata.get("progress", 0) or 0)
                            peers = sdata.get("peers", 0)
                            spd = sdata.get("speed_down", 0)

                            if st == "dl" or prog >= 100:
                                ready = True
                                break
                            elif st == "prebuf":
                                dp.update(max(12, prog), f"Almacenando bufer P2P: {prog}%\nPeers conectados: {peers}  |  Descarga: {spd} KB/s")
                            elif st == "check":
                                dp.update(15, f"Verificando fragmentos de video...\nPeers conectados: {peers}")
                            else:
                                dp.update(10, f"Buscando peers P2P...\nPeers conectados: {peers}  |  Descarga: {spd} KB/s")
                        except Exception as ex:
                            log(f"AceStream stat error: {ex}", level="warning")
                        if compat.wait_for_abort(0.35):
                            break

                    is_canceled = dp.iscanceled() or compat.abort_requested()
                    dp.close()

                    if is_canceled:
                        log("AceStream playback canceled by user", level="info")
                        if command_url:
                            try:
                                urllib.request.urlopen(f"{command_url}?method=stop", timeout=1.5)
                            except Exception:
                                pass
                            router.cache.delete("acestream:last_command_url")
                        if handle and handle > 0:
                            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                        return

                    if not ready:
                        if command_url:
                            try:
                                urllib.request.urlopen(f"{command_url}?method=stop", timeout=1.5)
                            except Exception:
                                pass
                            router.cache.delete("acestream:last_command_url")
                        ui.show_notification("Tiempo agotado: pocos peers en la red.")
                        log("AceStream prebuffering timed out", level="warning")
                        if handle and handle > 0:
                            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
                        return
                else:
                    dp.close()

                _deliver_acestream_item(playback_url or play_url, title, handle)
            else:
                _deliver_acestream_item(play_url, title, handle)
        else:
            ui.show_notification("Motor AceStream no reconocido.")
            if handle and handle > 0:
                xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
    except Exception as e:
        log(f"AceStream play error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error reproduciendo AceStream."))
        if handle and handle > 0:
            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())


def acestream_play(router):
    try:
        ace_hash = router.params.get("ace_hash", "")
        hash_type = router.params.get("hash_type", "id")
        title = router.params.get("title", "AceStream")

        if not ace_hash:
            ui.show_notification("Hash no valido.")
            if router.handle and router.handle > 0:
                xbmcplugin.setResolvedUrl(router.handle, False, xbmcgui.ListItem())
            return

        if router.params.get("manual") == "1":
            add_manual_acestream_history(ace_hash, title, hash_type=hash_type)

        play_acestream_hash(router, ace_hash, title, handle=router.handle, hash_type=hash_type)
    except Exception as e:
        log(f"AceStream play error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error al iniciar AceStream."))
        if router.handle and router.handle > 0:
            xbmcplugin.setResolvedUrl(router.handle, False, xbmcgui.ListItem())


def _extract_acestream_hash_and_type(text):
    if not text:
        return "", "id"
    cleaned = str(text).strip().strip("\"'")
    ih_match = re.search(r"infohash=([a-fA-F0-9]{40})", cleaned, re.I)
    if ih_match:
        return ih_match.group(1).lower(), "infohash"
    match = re.search(r"([a-fA-F0-9]{40})", cleaned)
    return (match.group(1).lower(), "id") if match else ("", "id")


def acestream_manual(router):
    try:
        text = ui.show_input("Pegar hash AceStream o acestream://")
        if not text:
            return

        ace_hash, hash_type = _extract_acestream_hash_and_type(text)
        if not ace_hash:
            ui.show_notification("Formato no valido. Usa un hash de 40 chars o acestream://")
            return

        add_manual_acestream_history(ace_hash, "AceStream Manual", hash_type=hash_type)
        play_acestream_hash(router, ace_hash, "AceStream Manual", handle=None, hash_type=hash_type)
    except Exception as e:
        log(f"AceStream manual error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error iniciando AceStream manual."))


def acestream_manual_qr(router):
    try:
        from resources.lib.websetup.lan_input import prompt_text_via_qr

        text = prompt_text_via_qr(
            title="Enviar enlace AceStream",
            prompt_label="Pega un enlace acestream://, URL getstream o un hash de 40 caracteres desde tu movil o navegador:",
            placeholder="acestream://0123456789abcdef...",
        )
        if not text:
            return

        ace_hash, hash_type = _extract_acestream_hash_and_type(text)
        if not ace_hash:
            ui.show_notification("Formato no valido. Usa un hash de 40 chars o acestream://")
            return

        add_manual_acestream_history(ace_hash, "AceStream QR", hash_type=hash_type)
        play_acestream_hash(router, ace_hash, "AceStream QR", handle=None, hash_type=hash_type)
    except Exception as e:
        log(f"AceStream manual QR error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error iniciando AceStream por QR."))


def acestream_clear_history(router):
    try:
        history_file = os.path.join(compat.addon_profile_dir(), "acestream_history.json")
        target_hash = router.params.get("ace_hash")
        if target_hash and os.path.exists(history_file):
            try:
                with open(history_file, "r", encoding="utf-8") as f:
                    items = json.load(f)
                items = [it for it in items if it.get("hash", "").lower() != target_hash.lower()]
                with open(history_file, "w", encoding="utf-8") as f:
                    json.dump(items, f, indent=2, ensure_ascii=False)
                ui.show_notification("Hash eliminado del historial.")
            except Exception:
                pass
        else:
            if os.path.exists(history_file):
                os.remove(history_file)
            ui.show_notification("Historial AceStream borrado.")
        xbmc.executebuiltin("Container.Refresh")
    except Exception as e:
        log(f"Error clearing acestream history: {e}", level="error")


def acestream_refresh(router):
    try:
        xbmcplugin.endOfDirectory(router.handle, succeeded=True)
        compat.wait_for_abort(0.2)

        from resources.lib.acestream import AceStreamClient
        ace = AceStreamClient()

        router.cache.delete("acestream:channels")
        router.cache.delete("acestream:trends:sports")
        router.cache.delete_prefix("acestream:health:")
        router.cache.delete_prefix("acestream:search:")

        ui.show_notification("Descargando lista actualizada...", time=3000)

        channels = ace.fetch_channels(force_refresh=True)
        if channels:
            ui.show_notification(f"Cargados {len(channels)} canales tradicionales!", time=3000)
        else:
            ui.show_notification("No se pudieron cargar canales.", time=3000)

        compat.wait_for_abort(0.8)
        xbmc.executebuiltin("Container.Refresh")
    except Exception as e:
        log(f"AceStream refresh error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error refrescando canales."))
