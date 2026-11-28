# AGENTS.md — Guía para Agentes de Codificación (Repository)

Este archivo proporciona contexto y directrices técnicas sobre la arquitectura del repositorio de addons de Kodi `repository.sonvice`.

---

## 1. Estructura del Repositorio

El directorio contiene los archivos necesarios para indexar, empaquetar y distribuir las actualizaciones de los addons de Sonvice para Kodi.

* **`repository.sonvice/` (Subdirectorio):** Contiene el código fuente y el `addon.xml` del propio complemento de repositorio.
* **`repo/` (Directorio de salida):** Carpeta autogenerada donde se almacenan las versiones en ZIP y los archivos de índice global `addons.xml` y `addons.xml.md5`.
* **`generator.py`:** Script en Python que automatiza la compilación del repositorio.
* **`index.html`:** Flat index generado automáticamente para permitir a los usuarios instalar los archivos ZIP agregando la URL directa en el gestor de archivos de Kodi.

---

## 2. CDN & Distribución (GitHub Pages + Fastly)

Para evitar bloqueos impuestos por ISPs (operadoras de internet) al dominio `raw.githubusercontent.com` y evitar los límites de cuota/403 de jsDelivr, el archivo `addon.xml` del propio repositorio (`repository.sonvice/repository.sonvice/addon.xml`) apunta a GitHub Pages con CDN global Fastly:

* Info: `https://sonvice.github.io/repository.sonvice/repo/addons.xml`
* Checksum: `https://sonvice.github.io/repository.sonvice/repo/addons.xml.md5`
* Datadir: `https://sonvice.github.io/repository.sonvice/repo/`

Cualquier cambio en la versión del repositorio o de los addons se sincronizará automáticamente a través de este CDN una vez que se haga `git push` a la rama `main` en GitHub.

---

## 3. Pautas para Actualizaciones

1. **No editar archivos en `repo/` directamente:** Estos archivos se sobrescriben cada vez que se ejecuta el script de empaquetado.
2. **Procedimiento para publicar actualizaciones:**
   - Modifica el código del addon deseado (ej: `plugin.video.stremio4kodi`).
   - Sube la versión del addon en su respectivo `addon.xml`.
   - Ejecuta:
     ```bash
     python3 generator.py
     ```
   - Haz commit de todos los archivos cambiados en este repositorio (incluyendo el directorio `repo/` y los ZIPs resultantes) y súbelo a GitHub:
     ```bash
     git add -A
     git commit -m "Publish vX.Y.Z: <resumen de cambios>"
     git push origin main
     ```

---

## 4. REGLA ESTRICTA DE INTERFAZ: PROHIBICIÓN ABSOLUTA DE EMOJIS (Iconos Nativos Únicamente)

> [!IMPORTANT]
> **LOS ADDONS Y COMPLEMENTOS NO DEBEN CONTENER EMOJIS BAJO NINGUNA CIRCUNSTANCIA.**
> Queda terminantemente prohibido insertar caracteres emoji Unicode (ej: 🏠, ⚡, 🎬, 🔥, 📺, 🍿, 🇪🇸, 🏆, 🔍, ⚙️, etc.) en etiquetas de menús (`label`), diálogos, notificaciones o archivos `settings.xml`.
> 
> * **Motivo técnico:** Las fuentes tipográficas estándar de Kodi (Estuary, CoreELEC, Android TV, LibreELEC) no incluyen glifos de emojis en sus tablas TTF y renderizan rectángulos rotos o caracteres basura vacíos (`[]` / ``).
> * **Solución obligatoria:** Si es necesario aportar riqueza visual a una entrada, se deben utilizar **únicamente iconos nativos de Kodi** mediante el parámetro `icon="DefaultX.png"`.
>   * Carpetas generales: `DefaultFolder.png`
>   * Películas: `DefaultMovies.png`
>   * Series: `DefaultTVShows.png`
>   * Seguir viendo / En progreso: `DefaultInProgressShows.png`
>   * Recientes / Novedades: `DefaultRecentlyAddedMovies.png` / `DefaultRecentlyAddedEpisodes.png`
>   * Plataformas y Estudios: `DefaultStudios.png`
>   * Ajustes / Programas: `DefaultAddonProgram.png`
>   * Búsqueda: `DefaultAddonsSearch.png`
>   * Géneros: `DefaultGenre.png`
>   * Años: `DefaultYear.png`
>   * Red / Magnets: `DefaultNetwork.png`
>   * Favoritos: `DefaultFavourites.png`

---

## 5. Política Estricta de Versiones (Dual-Version Retention: v4.x y v3.x)

El repositorio mantiene intencionadamente **únicamente dos versiones** de `plugin.video.stremio4kodi`:
1. **Última Versión Estable de la Rama v4 (`v4.1.9+`):** MediaCore + Configuración Móvil vía QR + Home Moderna + Widgets Kodi + Descargas en Reproducción (.mkv/.mp4).
   * **Regla estricta a partir de la v4:** Cada nueva versión de la rama v4 sustituye y elimina por completo a la anterior en el repositorio (`repo/plugin.video.stremio4kodi/` y raíz). Nunca se deben acumular versiones intermedias (ej. no dejar 4.1.0, 4.1.1... 4.1.7 cuando sale 4.1.8).
2. **Versión Antigua / Clásica (`v3.7.33`):** Versión monolítica legacy ligera para usuarios con dispositivos muy antiguos o que prefieran la interfaz tradicional de menús Stremio directos. Esta versión **siempre debe permanecer fija en el repositorio** y no debe ser eliminada.

> [!WARNING]
> **Sustitución Obligatoria en v4:** `generator.py` elimina automáticamente los ZIPs obsoletos de la rama v4 tanto de `repo/plugin.video.stremio4kodi/` como de la raíz del repositorio y del flat index `index.html`. Los usuarios únicamente deben poder elegir entre la versión más reciente de v4 y la última versión clásica de la rama v3 (v3.7.33).

---

## 6. Arquitectura de Distribución y Gestor de Archivos (index.html)

### 6.1. Prioridad Absoluta del Repositorio en `index.html`
Al agregar la URL de GitHub Pages en el Gestor de Archivos de Kodi (`https://sonvice.github.io/repository.sonvice/`), la página [`index.html`](file:///home/wilson/Pictures/plugin.video.stremio4kodi_v3.2.3/repository.sonvice/index.html) lista en **primer lugar** el archivo `repository.sonvice-X.X.X.zip` etiquetado como `Repositorio (Recomendado)`.

* **Motivo técnico crítico:** El motor VFS de Kodi (`zip://https://...`) **no es un gestor de descargas**. Si un usuario intenta instalar un addon pesado (>50 archivos) directamente desde un enlace ZIP remoto en "Instalar desde un archivo .zip", Kodi abre peticiones Range HTTP separadas para cada archivo y directorio, saturando el socket y arrojando el error `Failed to unpack archive`.
* **Flujo correcto:** El usuario instala primero el repositorio (`repository.sonvice-X.X.X.zip`, 2 ficheros, 0.5s) y luego instala el addon desde el repositorio oficial de Kodi, lo cual descarga el archivo completo a `special://home/addons/packages/` y lo extrae localmente a máxima velocidad, habilitando además las actualizaciones automáticas.

### 6.2. Reglas del Empaquetador (`generator.py`)
* **Entradas de Directorio Explícitas:** El empaquetador genera entradas `ZipInfo` con barra final (`dir/`) para cada subcarpeta, asegurando que el unzipper de Kodi reconozca la estructura de directorios en disco.
* **Resolución Flexible de Addons:** Si `../<addon_id>` no existe, `generator.py` resuelve `./<addon_id>` dentro de `repository.sonvice`.
* **Exclusión de Archivos Innecesarios:** Se descartan de los paquetes finales las carpetas `.git`, `.github`, `.antigravitycli`, `__pycache__`, `tests`, y archivos de desarrollo como `.gitignore`, `pyproject.toml`, `*.md` (`README.md`, `AGENTS.md`) y `.pdf`.
* **Preservación de Terceros en `repo/addons.xml`:** `generator.py` conserva las entradas de addons distribuidos externamente (como `service.subtitles.opensubtitles-stremio`) cuando regenera el índice global.

---

## 7. Arquitectura Moderna de `plugin.video.stremio4kodi` (Fases 1–3 / v4.2.0–v4.3.0)

### 7.1. Capa de Compatibilidad y Seguridad (Fase 1)
* **Compatibilidad Kodi 19–22 (`resources/lib/compat.py`):**
  * `AddonProxy` (`compat.ADDON`) recarga automáticamente los ajustes leyendo `mtime_ns`/`size` de `settings.xml`, garantizando sincronización inmediata entre WebSetup móvil, Ajustes de Kodi y el servicio en segundo plano.
  * Unifica metadatos mediante `InfoTagVideo` (Kodi 20+) con fallback a `ListItem.setInfo` / propiedades legacy (Kodi 19), detección de habilitación de addons mediante `System.AddonIsEnabled(...)` y esperas seguras vía `wait_for_abort` (>0s).
* **Saneamiento, Logs y Límites HTTP (`resources/lib/textutil.py` y clientes):**
  * `clean_text` / `escape_label` eliminan emojis Unicode y neutralizan etiquetas BBCode o macros `$INFO[...]` anidadas en metadatos externos.
  * `safe_url_for_log` y `sanitize_user_error` impiden filtrar tokens, API keys, rutas locales o stacktraces en notificaciones y logs.
  * Verificación TLS estricta por defecto en clientes HTTP (eliminado `verify=False` y `curl -k`) y tope máximo de descarga de respuestas JSON/XML en `8 MiB` (`MAX_RESPONSE_BYTES`).
* **Concurrencia Acotada (`resources/lib/fanout.py`):**
  * Sustitución de `ThreadPoolExecutor` en entorno Kodi embebido por hilos daemon con `queue.Queue` acotada (`map_bounded`, `collect_bounded`), eliminando bloqueos de apagado de intérpretes Python en Kodi.
* **Recuperación de Base de Datos y QR:**
  * `CacheDB._recover_corrupt_db()` respalda SQLite corruptas en `.corrupt.<ts>` y reconstruye el esquema automáticamente.
  * Los códigos QR temporales se generan con `tempfile.mkstemp` dentro de `compat.addon_profile_dir()` (nunca en la carpeta de instalación solo-lectura), y el servidor WebSetup bloquea tras `20` fallos de autenticación (`MAX_AUTH_FAILURES = 20`) usando comparación en tiempo constante (`hmac.compare_digest`).

### 7.2. Desacoplamiento de `mediacore` y Router Modular (Fase 2)
* **Núcleo Puro (`resources/lib/mediacore/`):** Cero importaciones `xbmc*` dentro de `mediacore`. La interacción UI (confirmación P2P, notificaciones) se inyecta mediante callbacks o DTOs (`PlaybackResult.fallback_notice`, `blocked_by_policy`), y `orchestrator.py` acepta inyección de dependencias para pruebas unitarias.
* **Router Diferido (`resources/lib/router.py` y `resources/lib/routes/`):**
  * `router.py` actúa como dispatcher ligero que importa los módulos de ruta bajo demanda y resuelve clientes de forma perezosa (`stremio`, `tmdb`, `trakt`, `resolver`, `cache`, `bitsearch`, `rt`).
  * Módulos de ruta: `common.py`, `home.py`, `catalogs.py`, `streams.py`, `acestream.py`, `engines.py`, `trakt.py` y `addons.py`.

### 7.3. Experiencia 10-Foot UX y Controles de Usuario (Fase 3 / v4.3.0–v4.3.3)
* **Menú Raíz Simplificado y Submenús Coherentes (`routes/home.py`):**
  * Menú principal limpio de 6–7 entradas orientadas a mando TV (`Seguir viendo`, `Peliculas`, `Series`, `Buscar`, `TV en Directo / Deportes` condicional, `Mi Biblioteca y Listas` -> `library_menu`, `Herramientas y Ajustes` -> `tools_menu`), preservando compatibilidad total con todas las rutas y widgets existentes (`home_hub`, `widget_*`, `favorites`, `history`, etc.).
* **Esperas Cancelables, Barra Monótona y Rendimiento de Búsqueda (`resources/lib/ui_async.py`, `stremio.py`, `tmdb.py`, `dht_search.py`, `mediacore/`, `service.py`):**
  * `run_cancellable(...)` ejecuta la resolución TMDB (`_resolve_tmdb_meta_for_streams`) y las consultas remotas (`streams`, `dht_search`, `trending`, `search_results`) en hilo daemon sondeando `DialogProgress.iscanceled()` y `done.wait(0.1)` para abrir la barra al instante y cancelar con *Atrás*, usando `ProgressReporter` y una curva asintótica estrictamente monótona hasta el 100% real.
  * `StremioClient._get()`, `TMDBClient._fetch_url()` y `BitsearchClient._get_json()` aplican presupuesto compartido de timeout (`deadline`) evitando cascadas 3× entre `urllib`/`requests`/`curl`; `SourcesManager` omite `LiveAceStreamSource` en contenido VOD (`movie`/`series`/`episode`) y reporta progreso por fuente.
  * `routes/streams.py` cierra el directorio virtual con `end_directory(..., succeeded=False)` (y TTL mínimo de caché de 1h–6h) y `PlaybackMonitor` registra `_playback_finished_naturally` al completar (`>= 92%`) para impedir que Kodi vuelva a lanzar la búsqueda al terminar la reproducción.
  * `confirm_next_episode_countdown(...)` sustituye `xbmc.sleep(1000)` en `PlaybackMonitor._try_next_episode` por incrementos de `0.25s`.
* **Priorización Multi-Idioma y Modo V.O. sin Ocultar Otras Fuentes (`settings.xml`, `config.py`, `rtn.py`, `ranker.py`, `streams.py`, `websetup/`):**
  * Ajustes `priority_lang_1`, `priority_lang_2` y `priority_lang_3` (también editables desde el QR móvil) para priorizar entre **Original V.O. (`vo`), Español (`es`), Inglés (`en`), Francés (`fr`), Portugués (`pt`), Alemán (`de`), Italiano (`it`), Hindi (`hi`) y Chino (`zh`)**.
  * `RTN.parse()` detecta etiquetas y códigos de esos idiomas y `ScoringEngine.process_and_rank()` en modo `Seeds` coloca primero caché Debrid (por prioridad de idioma) y luego torrents P2P ordenados por mayor número de semillas con prioridad de idioma como desempate (en modo `Quality` prioriza directamente el idioma configurado entre fuentes con semillas).
  * El selector de `streams` incluye ciclo rápido multi-idioma (`get_stream_filter_cycle()` -> Todos / idiomas prioritarios / `Modo V.O.`) y filtro *Solo Caché Debrid*.
* **Auto-Subtítulos Multi-Idioma y Subtítulo Dual para Aprendizaje (`subtitles.py`, `routes/common.py`, `service.py`):**
  * `prepare_subtitles_for_playback()` ordena por `Config.priority_languages()` + coincidencia de release (`_release_match_score`), pre-descarga subtítulos automáticamente al lanzar reproducción (`subs_auto_download`) y fusiona dos `.srt` (`merge_dual_srt` / `build_dual_subtitle_file`) cuando `subs_dual_enabled` está activo (`<font color="#B0BEC5">` nativo arriba + idioma objetivo abajo).
* **Metadatos y Miniatura Completos en el Reproductor Kodi OSD ("i") (`tmdb.py`, `routes/common.py`, `service.py`):**
  * `_enrich_playback_metadata()` y `build_playback_listitem()` propagan título, sinopsis, año, puntuación, géneros, duración, póster, miniatura (`thumb`) y fanart tanto al `ListItem` de reproducción como a `_playback_context`, y `PlaybackMonitor._apply_player_metadata()` reinyecta `updateInfoTag` y subtítulos al iniciar la reproducción.
* **Gestor de Addons Stremio + Entrada QR LAN (`addon_manager.py`, `routes/addons.py`, `websetup/lan_input.py`):**
  * Desde `Herramientas y Ajustes` o desde Ajustes (`Comet & Stremio`) permite añadir addons por teclado o enviando la URL desde el móvil vía QR efímero, activar/desactivar sin perder la URL (`disabled_stremio_addons`), reordenar prioridad, eliminar o restaurar valores por defecto, invalidando la caché `manifest*`.
* **Historial de Búsquedas, Filtros Rápidos y Control de Elementum:**
  * Tabla `search_history` en `CacheDB` (hasta 15 búsquedas recientes deduplicadas y botón de borrado) + ruta `search_qr`.
  * En el selector de `streams`, filtros en vivo alternables sin recargar fuentes: `Solo Espanol` (basado en `RTN.parse(...)["language"]`) y `Solo Cache Debrid`.
  * Ajuste opt-out `elementum_auto_config` (activado por defecto) en `Motores Torrent` para que usuarios avanzados eviten la reescritura del `settings.xml` de Elementum.

---

## 8. Verificación Automatizada y Empaquetado

Las pruebas unitarias ejecutan sin Kodi instalado mediante stubs herméticos (`plugin.video.stremio4kodi/tests/kodistubs/`):

```bash
python3 -m compileall -q plugin.video.stremio4kodi
python3 -m unittest discover -s plugin.video.stremio4kodi/tests -t plugin.video.stremio4kodi -v
python3 generator.py
```

* Los tests nunca deben empaquetarse en el ZIP distribuido (`generator.py` excluye `tests/`, `pyproject.toml`, `.github/`, `*.md`).
* `.github/workflows/ci.yml` valida compilación Python (`compileall`), reglas estrictas anti-emojis en XMLs/menús y la suite completa de tests en Python 3.9 y 3.12.

