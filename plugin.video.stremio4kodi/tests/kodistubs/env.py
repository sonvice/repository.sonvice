# -*- coding: utf-8 -*-
"""
Hermetic fake xbmc* modules for running unit and integration tests outside Kodi.
Snapshots sys.modules and reloads target modules cleanly on exit.
"""
import contextlib
import importlib
import os
import shutil
import sys
import tempfile
import types

STUB_MODULES = ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs")


class FakeInfoTagVideo:
    def __init__(self):
        self.data = {}

    def setTitle(self, v): self.data["title"] = v
    def setOriginalTitle(self, v): self.data["originaltitle"] = v
    def setTvShowTitle(self, v): self.data["tvshowtitle"] = v
    def setPlot(self, v): self.data["plot"] = v
    def setPlotOutline(self, v): self.data["plotoutline"] = v
    def setGenres(self, v): self.data["genre"] = list(v)
    def setYear(self, v): self.data["year"] = int(v)
    def setSeason(self, v): self.data["season"] = int(v)
    def setEpisode(self, v): self.data["episode"] = int(v)
    def setRating(self, v, votes=0, rating_type="imdb", isdefault=True): self.data["rating"] = float(v)
    def setDuration(self, v): self.data["duration"] = int(v)
    def setMediaType(self, v): self.data["mediatype"] = v
    def setPremiered(self, v): self.data["premiered"] = v
    def setFirstAired(self, v): self.data["aired"] = v
    def setIMDBNumber(self, v): self.data["imdbnumber"] = v
    def setMpaa(self, v): self.data["mpaa"] = v
    def setDirectors(self, v): self.data["director"] = list(v)
    def setWriters(self, v): self.data["writer"] = list(v)
    def setCountries(self, v): self.data["country"] = list(v)
    def setStudios(self, v): self.data["studio"] = list(v)
    def setTrailer(self, v): self.data["trailer"] = v
    def setPlaycount(self, v): self.data["playcount"] = int(v)
    def setResumePoint(self, pos, total=0.0):
        self.data["resume_pos"] = float(pos)
        self.data["resume_total"] = float(total)


class FakeListItem:
    def __init__(self, label="", label2="", path="", offscreen=False):
        self.label = label
        self.label2 = label2
        self.path = path
        self.art = {}
        self.properties = {}
        self.legacy_info = {}
        self.context_menu = []
        self.subtitles = []
        self._info_tag = FakeInfoTagVideo()

    def setArt(self, values):
        self.art.update(values or {})

    def setProperty(self, key, value):
        self.properties[key] = str(value)

    def getProperty(self, key):
        return self.properties.get(key, "")

    def setInfo(self, info_type, values):
        self.legacy_info[info_type] = dict(values or {})

    def getVideoInfoTag(self):
        return self._info_tag

    def addContextMenuItems(self, items):
        self.context_menu.extend(items or [])

    def setSubtitles(self, subs):
        self.subtitles = list(subs or [])

    def setMimeType(self, mime):
        self.properties["_mimetype"] = mime

    def setContentLookup(self, flag):
        self.properties["_content_lookup"] = str(flag)


class Env:
    def __init__(
        self,
        addon_root,
        profile_dir,
        settings=None,
        localized=None,
        kodi_version="21.0 Omega",
        cond_visibility=None,
        select_choice=-1,
        select_choices=None,
        yesno_choice=True,
        input_text="",
        abort=False,
        progress_cancel_after=None,
    ):
        self.addon_root = addon_root
        self.profile_dir = profile_dir
        self.settings = dict(settings or {})
        self.localized = dict(localized or {})
        self.kodi_version = kodi_version
        self.cond_visibility = dict(cond_visibility or {})
        self.select_choice = select_choice
        self.select_choices = list(select_choices) if select_choices is not None else None
        self.yesno_choice = yesno_choice
        self.input_text = input_text
        self.abort = abort
        self.progress_cancel_after = progress_cancel_after

        self.logs = []
        self.notifications = []
        self.ok_dialogs = []
        self.yesno_dialogs = []
        self.select_dialogs = []
        self.select_preselects = []
        self.directory_items = []
        self.end_directory_calls = []
        self.resolved_urls = []
        self.played_urls = []
        self.updated_info_tags = []
        self.playing_video = False
        self.builtins = []
        self.wait_calls = []
        self.progress_events = []
        self.open_settings_calls = 0
        self.window_props = {}
        self.addon_instances = 0


def _make_modules(env):
    # xbmc
    xbmc = types.ModuleType("xbmc")
    xbmc.LOGDEBUG = 0
    xbmc.LOGINFO = 1
    xbmc.LOGWARNING = 2
    xbmc.LOGERROR = 3

    def log(msg, level=0):
        env.logs.append((level, msg))

    def sleep(ms):
        env.wait_calls.append(("sleep", ms))

    def executebuiltin(cmd):
        env.builtins.append(cmd)

    def getInfoLabel(name):
        if name == "System.BuildVersion":
            return env.kodi_version
        return ""

    def getCondVisibility(expr):
        return bool(env.cond_visibility.get(expr, False))

    class Monitor:
        def waitForAbort(self, timeout=0):
            env.wait_calls.append(("waitForAbort", timeout))
            return env.abort

        def abortRequested(self):
            return env.abort

    class Player:
        def play(self, item="", listitem=None):
            env.played_urls.append((item, listitem))

        def isPlaying(self):
            return env.playing_video

        def isPlayingVideo(self):
            return env.playing_video

        def getPlayingFile(self):
            return env.played_urls[-1][0] if env.played_urls else ""

        def updateInfoTag(self, listitem):
            env.updated_info_tags.append(listitem)

    xbmc.log = log
    xbmc.sleep = sleep
    xbmc.executebuiltin = executebuiltin
    xbmc.getInfoLabel = getInfoLabel
    xbmc.getCondVisibility = getCondVisibility
    xbmc.Monitor = Monitor
    xbmc.Player = Player
    xbmc.executeJSONRPC = lambda payload: "{}"

    # xbmcgui
    xbmcgui = types.ModuleType("xbmcgui")
    xbmcgui.NOTIFICATION_INFO = "info"
    xbmcgui.NOTIFICATION_WARNING = "warning"
    xbmcgui.NOTIFICATION_ERROR = "error"
    xbmcgui.INPUT_ALPHANUM = 0
    xbmcgui.ListItem = FakeListItem

    class Dialog:
        def notification(self, heading, message, icon="info", time=3000, sound=True):
            env.notifications.append((heading, message, icon, time))

        def ok(self, heading, message):
            env.ok_dialogs.append((heading, message))

        def yesno(self, heading, message, **kwargs):
            env.yesno_dialogs.append((heading, message))
            return env.yesno_choice

        def select(self, heading, options, autoclose=0, preselect=-1, useDetails=False, **kwargs):
            env.select_dialogs.append((heading, list(options)))
            env.select_preselects.append(preselect)
            if env.select_choices is not None and env.select_choices:
                return env.select_choices.pop(0)
            return env.select_choice

        def input(self, heading, defaultt="", type=0):
            return env.input_text

    class DialogProgress:
        def __init__(self):
            self._canceled = False
            self._checks = 0

        def create(self, heading, message=""):
            self._canceled = False
            self._checks = 0
            env.progress_events.append(("create", heading, message))

        def update(self, percent, message=""):
            env.progress_events.append(("update", percent, message))

        def iscanceled(self):
            self._checks += 1
            rule = env.progress_cancel_after
            if isinstance(rule, bool):
                if rule:
                    self._canceled = True
            elif isinstance(rule, int) and self._checks >= rule:
                self._canceled = True
            return self._canceled

        def close(self):
            env.progress_events.append(("close",))

    class Window:
        def __init__(self, wid):
            self.wid = wid

        def setProperty(self, k, v):
            env.window_props[(self.wid, k)] = v

        def getProperty(self, k):
            return env.window_props.get((self.wid, k), "")

        def clearProperty(self, k):
            env.window_props.pop((self.wid, k), None)

    class WindowXMLDialog:
        def __init__(self, *args, **kwargs):
            pass

        def show(self):
            pass

        def close(self):
            pass

        def setProperty(self, k, v):
            pass

    xbmcgui.Dialog = Dialog
    xbmcgui.DialogProgress = DialogProgress
    xbmcgui.Window = Window
    xbmcgui.WindowXMLDialog = WindowXMLDialog

    # xbmcplugin
    xbmcplugin = types.ModuleType("xbmcplugin")
    xbmcplugin.SORT_METHOD_UNSORTED = 0

    def addDirectoryItem(handle, url, listitem, isFolder=False):
        env.directory_items.append((handle, url, listitem, isFolder))
        return True

    def endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=True):
        env.end_directory_calls.append((handle, succeeded, updateListing, cacheToDisc))

    def setResolvedUrl(handle, succeeded, listitem):
        env.resolved_urls.append((handle, succeeded, listitem))

    xbmcplugin.addDirectoryItem = addDirectoryItem
    xbmcplugin.endOfDirectory = endOfDirectory
    xbmcplugin.setResolvedUrl = setResolvedUrl
    xbmcplugin.setContent = lambda h, c: None
    xbmcplugin.addSortMethod = lambda h, m: None

    # xbmcaddon
    xbmcaddon = types.ModuleType("xbmcaddon")

    class FakeAddon:
        def __init__(self, addon_id="plugin.video.stremio4kodi"):
            env.addon_instances += 1
            self._id = addon_id

        def getAddonInfo(self, key):
            if key == "id":
                return self._id
            if key == "name":
                return "Stremio for Kodi"
            if key == "path":
                return env.addon_root
            if key == "profile":
                return env.profile_dir
            return ""

        def getSetting(self, key):
            return str(env.settings.get(key, ""))

        def setSetting(self, key, value):
            env.settings[key] = str(value)

        def getLocalizedString(self, string_id):
            return env.localized.get(int(string_id), "")

        def openSettings(self):
            env.open_settings_calls += 1

    xbmcaddon.Addon = FakeAddon

    # xbmcvfs
    xbmcvfs = types.ModuleType("xbmcvfs")
    xbmcvfs.translatePath = (
        lambda p: p.replace("special://profile/addon_data/plugin.video.stremio4kodi/", env.profile_dir + os.sep)
        .replace("special://profile/", env.profile_dir + os.sep)
        .replace("special://temp/", os.path.join(env.profile_dir, "temp") + os.sep)
    )
    xbmcvfs.exists = os.path.exists
    xbmcvfs.mkdirs = lambda p: os.makedirs(p, exist_ok=True)

    return {
        "xbmc": xbmc,
        "xbmcgui": xbmcgui,
        "xbmcplugin": xbmcplugin,
        "xbmcaddon": xbmcaddon,
        "xbmcvfs": xbmcvfs,
    }


@contextlib.contextmanager
def install_kodi_stubs(reload=(), **env_kwargs):
    addon_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    tmp_dir = tempfile.mkdtemp(prefix="s4k_test_")
    env = Env(addon_root=addon_root, profile_dir=tmp_dir, **env_kwargs)
    fakes = _make_modules(env)

    reload_names = tuple(reload)
    evict_names = [
        name for name in list(sys.modules.keys())
        if name == "resources" or name.startswith("resources.lib.")
    ]
    all_saved_names = list(dict.fromkeys(list(STUB_MODULES) + list(reload_names) + evict_names))
    saved_modules = {name: sys.modules.get(name) for name in all_saved_names}
    parents = {}
    saved_attrs = {}
    for name in list(dict.fromkeys(list(reload_names) + evict_names)):
        if "." in name:
            pname, leaf = name.rsplit(".", 1)
            parent = sys.modules.get(pname)
            parents[name] = (parent, leaf)
            saved_attrs[name] = getattr(parent, leaf, None) if parent is not None and hasattr(parent, leaf) else None

    try:
        sys.modules.update(fakes)
        for name in evict_names:
            if name.startswith("resources.lib."):
                sys.modules.pop(name, None)
        for name in reload_names:
            sys.modules.pop(name, None)
        for name in list(parents.keys()):
            parent, leaf = parents[name]
            if parent is not None and hasattr(parent, leaf):
                delattr(parent, leaf)
        reloaded = {name.rsplit(".", 1)[-1]: importlib.import_module(name) for name in reload_names}
        yield types.SimpleNamespace(env=env, **reloaded)
    finally:
        for name in list(sys.modules.keys()):
            if name.startswith("resources.lib.") and name not in saved_modules:
                sys.modules.pop(name, None)
        for name, orig in saved_modules.items():
            if orig is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = orig
        for name, (parent, leaf) in parents.items():
            if parent is None:
                continue
            orig_attr = saved_attrs.get(name)
            if orig_attr is None:
                if hasattr(parent, leaf):
                    delattr(parent, leaf)
            else:
                setattr(parent, leaf, orig_attr)
        shutil.rmtree(tmp_dir, ignore_errors=True)
