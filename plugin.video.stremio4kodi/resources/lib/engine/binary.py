# -*- coding: utf-8 -*-
"""
Installer & platform resolver for the embedded rivulet-engine binary and Android
c-shared companion library (`librivulet-engine.so`). Pure Python (zero xbmc* imports).
"""
import errno
import hashlib
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile

GITHUB_REPO = "rivulet-kodi/rivulet-engine"
SERVER_TAG = "v0.34.0"
USER_AGENT = "plugin.video.stremio4kodi"

BINARY_NAME = "rivulet-engine"
LIBRARY_NAME = "librivulet-engine.so"
PART_SUFFIX = ".part"
TAG_STAMP_NAME = ".server-tag"
TAG_STAMP_READ_LIMIT = 64

DOWNLOAD_CHUNK_SIZE = 64 * 1024
REQUEST_TIMEOUT = 30
DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_BACKOFF = 2.0
VERIFY_TIMEOUT = 15
VERIFY_ETXTBSY_ATTEMPTS = 5
VERIFY_ETXTBSY_DELAY = 0.1

CREATE_NO_WINDOW = 0x08000000
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0

_APPLE_MOBILE_PLATFORMS = ("ios", "ipados", "tvos")
_APPLE_MOBILE_MODEL_PREFIXES = ("iphone", "ipad", "ipod", "appletv")
_ANDROID_APP_DATA_RE = re.compile(r"/Android/data/([^/]+)/files/")

# Pinned SHA-256 digests for rivulet-engine v0.34.0 official release archives
PINNED_SHA256 = {
    ("Android", "arm64"): "9ad2f580cd531aedf0965e0577cf101db7b2383cdad8057cbfec21f8ab5280a3",
    ("Android", "armv7"): "208294d08cdd89010c36019fe03c9149e615a6438d0df000972ef3159ae61f72",
    ("Android", "i386"): "8600b02b130c9dc79978836a554829243619480e6ce447880f5b9eabec28bcf7",
    ("Android", "x86_64"): "3b5836b768fdd082fb993fa44d1dfeb45b0af0a9e8e5d3fd912278783ddd6842",
    ("Darwin", "arm64"): "5b2aafcafc2e437d35ae963632d9c9c78d619efa10229ce3dc46fe0a61fc565b",
    ("Darwin", "x86_64"): "0702b9b9254d4f7b0b1d9f4c0ebfd1e9c8e8bc11f07348bd3108b834e3eac9ac",
    ("Linux", "arm64"): "d199381b25ecca4ce9edd65f54dd66e2827267ea4b711137e1a722bb91dd85ab",
    ("Linux", "armv7"): "80614646ab81f9cf59d89c71d6d893dd5d4a79283caba42ea5ae0f18b58d9a2d",
    ("Linux", "x86_64"): "800a470fa33eada0cdfd02886325da30ba8cb8cc7276f6d8414a8c6c7c5c52b8",
    ("Windows", "arm64"): "ea2464207b35b3121595214d3770aecc491d610dbb0e0b92fb711f844d6405cf",
    ("Windows", "x86_64"): "b2f65e73948824865e1febbb2c2c0e105e9c9730841f305e1e50052eeafa549f",
}


class DownloadError(Exception):
    """Raised when downloading, verifying, or extracting rivulet-engine fails."""


class NoAssetError(DownloadError):
    """Raised when no pinned rivulet-engine binary matches this OS/arch."""


class UnsupportedPlatformError(DownloadError):
    """Raised when this platform blocks running downloaded native executables."""


def no_window_kwargs():
    """Suppress transient console windows when spawning on Windows GUI Kodi."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()  # type: ignore[attr-defined]
    startupinfo.dwFlags |= STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = SW_HIDE
    return {"creationflags": CREATE_NO_WINDOW, "startupinfo": startupinfo}


def _is_android() -> bool:
    if os.environ.get("ANDROID_ROOT") or os.environ.get("ANDROID_STORAGE"):
        return True
    return "android" in sys.platform.lower()


def _apple_mobile_os():
    machine = (platform.machine() or "").lower()
    sys_plat = sys.platform.lower()
    if not (sys_plat in _APPLE_MOBILE_PLATFORMS or machine.startswith(_APPLE_MOBILE_MODEL_PREFIXES)):
        return None
    if sys_plat == "tvos" or machine.startswith("appletv"):
        return "tvOS"
    return "iOS"


def _is_32bit_userspace() -> bool:
    """Detect 32-bit userspace/Python running atop a 64-bit kernel (e.g. CoreELEC-ng armhf on aarch64)."""
    return struct.calcsize("P") * 8 == 32


def platform_key():
    """Return `(os_name, arch)` matching rivulet-engine release naming."""
    if _is_android():
        os_name = "Android"
    else:
        system = platform.system()
        os_name = _apple_mobile_os() or {
            "Linux": "Linux",
            "Darwin": "Darwin",
            "Windows": "Windows",
        }.get(system, system)

    machine = (platform.machine() or "").lower()
    userspace_32 = _is_32bit_userspace()
    if machine in ("x86_64", "amd64"):
        arch = "i386" if userspace_32 else "x86_64"
    elif machine in ("i386", "i686", "x86"):
        arch = "i386"
    elif machine in ("aarch64", "arm64", "arm64-v8a"):
        arch = "armv7" if userspace_32 else "arm64"
    elif machine.startswith("armv7") or machine in ("armhf", "armeabi-v7a", "armv8l"):
        arch = "armv7"
    elif machine.startswith("armv6"):
        arch = "armv6"
    else:
        arch = machine or "unknown"
    return os_name, arch


def android_bin_dirs(profile_dir: str, addon_id: str):
    """Return writable app-private Android `/data` directories avoiding noexec `/storage`."""
    if not _is_android() or not profile_dir:
        return []
    match = _ANDROID_APP_DATA_RE.search(profile_dir)
    if not match:
        return []
    package = match.group(1)
    return [
        os.path.join("/data/user/0", package, "files", addon_id, "bin"),
        os.path.join("/data/data", package, "files", addon_id, "bin"),
    ]


def install_dir(profile_dir: str, addon_id: str) -> str:
    """Resolve install directory for binary/library across desktop and Android."""
    for candidate in android_bin_dirs(profile_dir, addon_id):
        files_dir = os.path.dirname(os.path.dirname(candidate))
        if os.path.isdir(files_dir) and os.access(files_dir, os.W_OK):
            return candidate
    return os.path.join(profile_dir, "bin")


def _target_member_name(os_name: str) -> str:
    return BINARY_NAME + (".exe" if os_name == "Windows" else "")


def resolve_binary(dest_dir: str):
    """Return path to executable if installed in `dest_dir`, else None."""
    if not dest_dir:
        return None
    os_name, _ = platform_key()
    path = os.path.join(dest_dir, _target_member_name(os_name))
    return path if os.path.isfile(path) else None


def resolve_library(dest_dir: str):
    """Return path to Android c-shared `librivulet-engine.so` if installed, else None."""
    if not dest_dir:
        return None
    path = os.path.join(dest_dir, LIBRARY_NAME)
    return path if os.path.isfile(path) else None


def installed_tag(dest_dir: str):
    """Return installed SERVER_TAG string or None."""
    if not dest_dir:
        return None
    stamp = os.path.join(dest_dir, TAG_STAMP_NAME)
    try:
        with open(stamp, "r", encoding="utf-8") as fh:
            return fh.read(TAG_STAMP_READ_LIMIT).strip() or None
    except OSError:
        return None


def select_asset(os_name: str, arch: str):
    """Return `{"name", "url", "sha256"}` for the pinned release asset or None."""
    sha256 = PINNED_SHA256.get((os_name, arch))
    if sha256 is None and os_name == "Android":
        return select_asset("Linux", arch)
    if sha256 is None:
        return None
    ext = "zip" if os_name == "Windows" else "tar.gz"
    name = f"rivulet-engine_{os_name}_{arch}.{ext}"
    url = f"https://github.com/{GITHUB_REPO}/releases/download/{SERVER_TAG}/{name}"
    return {"name": name, "url": url, "sha256": sha256}


def _safe_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _is_safe_member(name: str) -> bool:
    if not name:
        return False
    norm = name.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        return False
    return ".." not in norm.split("/")


def _find_tar_member(tar_obj, target_name: str):
    for info in tar_obj.getmembers():
        if info.isfile() and _is_safe_member(info.name) and os.path.basename(info.name) == target_name:
            return info
    raise DownloadError(f"El archivo no contiene {target_name}")


def _find_zip_member(zf_obj, target_name: str):
    for info in zf_obj.infolist():
        if not info.is_dir() and _is_safe_member(info.filename) and os.path.basename(info.filename) == target_name:
            return info
    raise DownloadError(f"El archivo ZIP no contiene {target_name}")


def _extract_member(archive_path: str, asset_name: str, target_name: str, dest_path: str) -> None:
    if asset_name.endswith(".zip"):
        with zipfile.ZipFile(archive_path) as zf:
            member = _find_zip_member(zf, target_name)
            with zf.open(member) as src, open(dest_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
    else:
        with tarfile.open(archive_path, mode="r:*") as tar:
            member = _find_tar_member(tar, target_name)
            src = tar.extractfile(member)
            if src is None:
                raise DownloadError(f"No se pudo extraer {target_name}")
            with src, open(dest_path, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _extract_library_companion(archive_path: str, asset_name: str, dest_dir: str) -> None:
    """Extract optional Android `librivulet-engine.so` companion silently when present."""
    lib_final = os.path.join(dest_dir, LIBRARY_NAME)
    lib_tmp = lib_final + PART_SUFFIX
    try:
        _extract_member(archive_path, asset_name, LIBRARY_NAME, lib_tmp)
        os.replace(lib_tmp, lib_final)
    except (DownloadError, OSError, tarfile.TarError, zipfile.BadZipFile, EOFError):
        _safe_remove(lib_tmp)


def _download_to_file(url: str, dest_path: str, progress_cb=None, sleep_fn=None) -> str:
    sleeper = sleep_fn or time.sleep
    last_exc = None
    for attempt in range(DOWNLOAD_ATTEMPTS):
        if attempt > 0:
            sleeper(DOWNLOAD_BACKOFF * attempt)
        digest = hashlib.sha256()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                total = None
                cl = resp.headers.get("Content-Length")
                if cl and str(cl).isdigit():
                    total = int(cl)
                done = 0
                with open(dest_path, "wb") as fh:
                    while True:
                        chunk = resp.read(DOWNLOAD_CHUNK_SIZE)
                        if not chunk:
                            break
                        fh.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        if progress_cb is not None:
                            progress_cb(done, total)
            return digest.hexdigest()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if 400 <= exc.code < 500 and exc.code not in (408, 429):
                break
        except DownloadError:
            _safe_remove(dest_path)
            raise
        except Exception as exc:
            last_exc = exc
    _safe_remove(dest_path)
    raise DownloadError(f"Fallo descargando motor integrado: {last_exc}")


def verify_executable(path: str) -> None:
    """Confirm binary can be exec()'d; raises UnsupportedPlatformError on EACCES/ENOEXEC."""
    for attempt in range(VERIFY_ETXTBSY_ATTEMPTS):
        try:
            subprocess.run(
                [path, "version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=VERIFY_TIMEOUT,
                **no_window_kwargs(),
            )
            return
        except OSError as exc:
            if exc.errno != errno.ETXTBSY:
                raise UnsupportedPlatformError(f"{path} no es ejecutable en este dispositivo") from exc
            if attempt + 1 < VERIFY_ETXTBSY_ATTEMPTS:
                time.sleep(VERIFY_ETXTBSY_DELAY)
        except subprocess.TimeoutExpired:
            return


def install_binary(dest_dir: str, progress_cb=None, sleep_fn=None, verify_exec: bool = True) -> str:
    """Download, SHA-256 verify, extract, and validate `rivulet-engine` in `dest_dir`."""
    apple_mobile = _apple_mobile_os()
    if apple_mobile:
        raise UnsupportedPlatformError(
            f"{apple_mobile} bloquea binarios locales; usa TorrServer remoto o Debrid."
        )

    os_name, arch = platform_key()
    if arch == "armv6":
        raise UnsupportedPlatformError("Esta CPU ARMv6 no soporta el motor integrado.")

    asset = select_asset(os_name, arch)
    if asset is None:
        raise NoAssetError(f"Sin binario disponible para {os_name}/{arch}")

    os.makedirs(dest_dir, exist_ok=True)
    archive_path = os.path.join(dest_dir, ".rivulet-engine" + PART_SUFFIX)
    target_name = _target_member_name(os_name)
    final_path = os.path.join(dest_dir, target_name)
    tmp_bin = final_path + PART_SUFFIX

    try:
        digest = _download_to_file(asset["url"], archive_path, progress_cb=progress_cb, sleep_fn=sleep_fn)
        if digest.lower() != asset["sha256"].lower():
            raise DownloadError(f"Checksum SHA-256 invalido para {asset['name']}")

        _extract_library_companion(archive_path, asset["name"], dest_dir)
        _extract_member(archive_path, asset["name"], target_name, tmp_bin)
        if os_name != "Windows":
            os.chmod(tmp_bin, 0o755)
        if verify_exec:
            verify_executable(tmp_bin)
        os.replace(tmp_bin, final_path)
        with open(os.path.join(dest_dir, TAG_STAMP_NAME), "w", encoding="utf-8") as fh:
            fh.write(SERVER_TAG + "\n")
        return final_path
    except Exception:
        _safe_remove(tmp_bin)
        raise
    finally:
        _safe_remove(archive_path)
