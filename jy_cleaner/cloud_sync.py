"""JY File Cleaner - Comprehensive Cloud Sync & OneDrive Protection System.

Provides dynamic detection of OneDrive (Personal, Business), Dropbox, Google Drive,
iCloud Drive, Synology Drive, and Windows Files-On-Demand / Cloud Reparse Points.
Prevents accidental data loss, unintended downloads of online-only files,
and guarantees cloud sync files remain strictly read-only during all cleanup operations.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
from typing import Dict, List, Optional, Set, Tuple

# Windows File Attribute Constants for Cloud / Reparse Points
FILE_ATTRIBUTE_READONLY = 0x00000001
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_ATTRIBUTE_OFFLINE = 0x00001000
FILE_ATTRIBUTE_PINNED = 0x00080000
FILE_ATTRIBUTE_UNPINNED = 0x00100000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000

# Cloud recall attribute mask (files that reside in cloud and require network to fetch contents)
CLOUD_RECALL_MASK = (
    FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_UNPINNED
)

# Known cloud sync directory names (case-insensitive substring/part matches)
KNOWN_CLOUD_DIR_NAMES = {
    "onedrive",
    "onedrive - ",
    "onedrive-",
    "dropbox",
    "google drive",
    "googledrive",
    "icloud drive",
    "iclouddrive",
    "synologydrive",
    "synology drive",
    "box sync",
    "box-sync",
    "nextcloud",
    "owncloud",
}

_CACHED_CLOUD_ROOTS: Optional[Set[Path]] = None
_ONEDRIVE_ROOT_VARS = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial", "OneDriveDefault")

_WIN_GET_FILE_ATTRIBUTES = None
if sys.platform == "win32":
    try:
        _k32 = ctypes.WinDLL("kernel32")
        _WIN_GET_FILE_ATTRIBUTES = _k32.GetFileAttributesW
        _WIN_GET_FILE_ATTRIBUTES.argtypes = [wintypes.LPCWSTR]
        _WIN_GET_FILE_ATTRIBUTES.restype = wintypes.DWORD
    except Exception:
        _WIN_GET_FILE_ATTRIBUTES = None


def _get_windows_file_attributes(path_str: str) -> int:
    """Get native Windows file attributes via cached GetFileAttributesW binding."""
    if _WIN_GET_FILE_ATTRIBUTES is None:
        return 0
    try:
        attrs = _WIN_GET_FILE_ATTRIBUTES(path_str)
        if attrs == 0xFFFFFFFF:  # INVALID_FILE_ATTRIBUTES
            return 0
        return attrs
    except Exception:
        return 0


def get_cloud_sync_roots(force_refresh: bool = False) -> Set[Path]:
    """Dynamically discover active and configured cloud sync root directories."""
    global _CACHED_CLOUD_ROOTS
    if _CACHED_CLOUD_ROOTS is not None and not force_refresh:
        # Still overlay current os.environ roots in case of dynamic environment change / patch
        roots = set(_CACHED_CLOUD_ROOTS)
        for env_name in _ONEDRIVE_ROOT_VARS:
            val = os.environ.get(env_name)
            if val:
                try:
                    roots.add(Path(os.path.abspath(val)))
                except Exception:
                    pass
        return roots

    roots: Set[Path] = set()

    # 1. Environment variables
    for env_name in _ONEDRIVE_ROOT_VARS:
        val = os.environ.get(env_name)
        if val:
            try:
                roots.add(Path(os.path.abspath(val)))
            except Exception:
                pass

    # 2. Known UserProfile directories
    user_profile = os.environ.get("USERPROFILE")
    if user_profile and os.path.isdir(user_profile):
        try:
            for entry in os.listdir(user_profile):
                entry_lower = entry.lower()
                if any(cloud_name in entry_lower for cloud_name in ("onedrive", "dropbox", "google drive", "googledrive", "icloud")):
                    candidate = Path(user_profile, entry)
                    if candidate.is_dir():
                        roots.add(candidate.resolve())
        except (PermissionError, OSError):
            pass

    # 3. Windows Registry inspection (OneDrive configured accounts)
    if sys.platform == "win32":
        try:
            import winreg

            # Personal / Business account UserFolder
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\OneDrive\Accounts") as accounts_key:
                    num_subkeys = winreg.QueryInfoKey(accounts_key)[0]
                    for i in range(num_subkeys):
                        subkey_name = winreg.EnumKey(accounts_key, i)
                        try:
                            with winreg.OpenKey(accounts_key, subkey_name) as acc_key:
                                user_folder, _ = winreg.QueryValueEx(acc_key, "UserFolder")
                                if user_folder:
                                    roots.add(Path(os.path.abspath(user_folder)))
                        except OSError:
                            continue
            except OSError:
                pass

            # Redirected User Shell Folders (e.g. OneDrive KFM: Known Folder Move)
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as sf_key:
                    for val_name in ("Personal", "My Pictures", "Desktop", "{0DDD015D-B061-45D3-8E1F-CCBD62656AC5}"):
                        try:
                            raw_val, _ = winreg.QueryValueEx(sf_key, val_name)
                            expanded = os.path.expandvars(raw_val)
                            if "onedrive" in expanded.lower():
                                roots.add(Path(os.path.abspath(expanded)))
                        except OSError:
                            continue
            except OSError:
                pass
        except Exception:
            pass

    _CACHED_CLOUD_ROOTS = roots
    return _CACHED_CLOUD_ROOTS


def _is_within_norm(p_norm: str, root_norm: str) -> bool:
    if p_norm == root_norm:
        return True
    sep = os.sep
    if not root_norm.endswith(sep):
        root_norm += sep
    return p_norm.startswith(root_norm)


def _is_cloud_directory_name(part: str) -> bool:
    return part in KNOWN_CLOUD_DIR_NAMES or part.startswith((
        "onedrive - ", "onedrive-", "onedrive ",
        "dropbox (", "dropbox - ", "dropbox-", "google drive (", "google drive -",
    ))


def is_cloud_sync_path(path: str | Path) -> bool:
    """Strictly determine if a path belongs to a cloud-synced storage area."""
    raw_abs = os.path.abspath(str(path))
    return _is_cloud_path(raw_abs, os.path.normcase(raw_abs))


def _is_cloud_path(raw_abs: str, p_norm: str, *, include_online_only: bool = False) -> bool:
    # Real-time environment variable inspection (strict prefix boundary check)
    for env_name in _ONEDRIVE_ROOT_VARS:
        val = os.environ.get(env_name)
        if val:
            try:
                r_norm = os.path.normcase(os.path.abspath(val))
                if _is_within_norm(p_norm, r_norm):
                    return True
            except Exception:
                pass

    # The current environment roots were already checked. Retain the discovered
    # roots and their existing refresh behavior, without overlaying them again.
    roots = _CACHED_CLOUD_ROOTS if include_online_only else None
    if roots is None:
        roots = get_cloud_sync_roots()
    for root in roots:
        if _is_within_norm(p_norm, os.path.normcase(os.path.abspath(str(root)))):
            return True

    # Only a leaf that matches a cloud directory name needs a file type lookup.
    parent, _, leaf = p_norm.rstrip(os.sep).rpartition(os.sep)
    for part in parent.split(os.sep):
        if _is_cloud_directory_name(part):
            return True
    if (_is_cloud_directory_name(leaf) and not os.path.isfile(raw_abs)
            and ("." not in leaf or os.path.isdir(raw_abs))):
        return True

    # Check 3: Native Windows File Attributes (Reparse Point or Cloud Sync recall)
    attrs = _get_windows_file_attributes(raw_abs)
    if not attrs:
        return include_online_only and is_cloud_file_online_only(raw_abs)
    recall_mask = CLOUD_RECALL_MASK if include_online_only else CLOUD_RECALL_MASK & ~FILE_ATTRIBUTE_UNPINNED
    return bool(attrs & recall_mask or
                attrs & FILE_ATTRIBUTE_REPARSE_POINT and attrs & (FILE_ATTRIBUTE_PINNED | FILE_ATTRIBUTE_UNPINNED))


def is_cloud_file_online_only(path: str | Path) -> bool:
    """Check if file is an online-only stub (data not on local disk).

    Reading contents of such files triggers unintended network downloads and freezes.
    """
    p_str = str(Path(path).resolve()) if not isinstance(path, str) else path
    attrs = _get_windows_file_attributes(p_str)
    if not attrs:
        return False
    return bool(attrs & CLOUD_RECALL_MASK)


def get_cloud_protection_reason(path: str | Path) -> str:
    """Return user-friendly explanation of why a cloud-synced path is protected."""
    p_str = str(path).lower()
    if is_cloud_file_online_only(path):
        return "온라인 전용 클라우드 파일 보호 (로컬 데이터 없음 · 네트워크 다운로드 방지)"
    if "onedrive" in p_str:
        return "OneDrive 동기화 파일 보호 (클라우드 데이터 손실 및 동기화 충돌 방지)"
    if "dropbox" in p_str:
        return "Dropbox 동기화 파일 보호 (동기화 원본 보존)"
    if "google" in p_str:
        return "Google Drive 동기화 파일 보호 (클라우드 원본 보존)"
    if "icloud" in p_str:
        return "iCloud Drive 동기화 파일 보호 (클라우드 원본 보존)"
    return "클라우드 동기화 보존 영역 (원격 동기화 파일 안전 보호)"
