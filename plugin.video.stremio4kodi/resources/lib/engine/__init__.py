# -*- coding: utf-8 -*-
"""
Embedded torrent streaming engine (rivulet-engine binary + Android .so supervisor).
Pure Python (zero xbmc* imports) for unit testability and clean separation.
"""

from resources.lib.engine.binary import (
    BINARY_NAME,
    LIBRARY_NAME,
    PINNED_SHA256,
    SERVER_TAG,
    DownloadError,
    NoAssetError,
    UnsupportedPlatformError,
    android_bin_dirs,
    install_binary,
    install_dir,
    installed_tag,
    no_window_kwargs,
    platform_key,
    resolve_binary,
    resolve_library,
    select_asset,
)
from resources.lib.engine.runtime import (
    DEFAULT_EMBEDDED_URL,
    EmbeddedEngineSupervisor,
    LibraryServer,
    ServerProcess,
    bind_address_overlay,
    get_supervisor,
    probe_alive,
)

__all__ = [
    "BINARY_NAME",
    "DEFAULT_EMBEDDED_URL",
    "DownloadError",
    "EmbeddedEngineSupervisor",
    "LIBRARY_NAME",
    "LibraryServer",
    "NoAssetError",
    "PINNED_SHA256",
    "SERVER_TAG",
    "ServerProcess",
    "UnsupportedPlatformError",
    "android_bin_dirs",
    "bind_address_overlay",
    "get_supervisor",
    "install_binary",
    "install_dir",
    "installed_tag",
    "no_window_kwargs",
    "platform_key",
    "probe_alive",
    "resolve_binary",
    "resolve_library",
    "select_asset",
]
