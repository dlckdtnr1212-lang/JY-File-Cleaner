"""JY File Cleaner - Empty Folder Scanner & Remover.

Finds and safely removes empty folders, respecting system and repository protection rules.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .cloud_sync import is_cloud_sync_path
from .core import (
    RECYCLE_DESTINATION,
    CleanupHistory,
    SafetyError,
    check_user_protection,
    fingerprint,
    is_link,
    is_system_or_runtime_protected,
    user_protection_reason,
)
from .recycle import recycle

# Protected folder names that should never be scanned or removed as empty folders
PROTECTED_DIR_NAMES = {
    "windows",
    "program files",
    "program files (x86)",
    "system volume information",
    "$recycle.bin",
    "appdata",
    ".git",
    ".svn",
    ".hg",
}


@dataclass
class EmptyFolderResult:
    empty_folders: list[str] = field(default_factory=list)
    total_scanned: int = 0
    protected_skipped: int = 0
    error_count: int = 0
    cancelled: bool = False


def is_protected_dir(dirpath: str) -> bool:
    """Check if any path component belongs to protected system, VCS, runtime or Cloud sync directories."""
    if not dirpath:
        return True

    if user_protection_reason(dirpath):
        return True

    # Strict cloud sync protection
    if is_cloud_sync_path(dirpath):
        return True

    # Windows registry, system, browser runtime, dev project environment protection
    is_prot, _ = is_system_or_runtime_protected(dirpath)
    if is_prot:
        return True

    norm = os.path.normpath(dirpath).lower()
    parts = norm.split(os.sep)
    for part in parts:
        if part in PROTECTED_DIR_NAMES:
            return True
    return False


def _check_folder_path(path: Path) -> os.stat_result:
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if is_link(info):
            raise SafetyError(f"정션·심볼릭 링크·재파스 경로 제외: {part}")
        if not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(str(part))
        # Windows volumes can mark the drive root itself hidden and system.
        if part == part.parent and part != path:
            continue
        attributes = getattr(info, "st_file_attributes", 0)
        if attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_READONLY):
            raise SafetyError(f"숨김·시스템·읽기 전용 폴더 제외: {part}")
    return info


def find_empty_folders(
    root_path: str | Path,
    callback: Callable[[str, int], bool] | None = None,
) -> EmptyFolderResult:
    """Find empty leaf folders without entering protected directories."""
    root = Path(os.path.abspath(root_path))
    result = EmptyFolderResult()
    pending = [root]

    while pending and not result.cancelled:
        folder = pending.pop()
        result.total_scanned += 1
        try:
            _check_folder_path(folder)
            if is_protected_dir(str(folder)):
                result.protected_skipped += 1
                continue
            with os.scandir(folder) as entries:
                empty = True
                for entry in entries:
                    empty = False
                    if entry.is_dir(follow_symlinks=False) or entry.is_symlink():
                        pending.append(Path(entry.path))
            if empty and folder != root:
                if user_protection_reason(folder, recursive=True):
                    result.protected_skipped += 1
                else:
                    result.empty_folders.append(str(folder))
                    if callback and callback(str(folder), len(result.empty_folders)):
                        result.cancelled = True
        except SafetyError:
            result.protected_skipped += 1
        except OSError:
            result.error_count += 1

    return result


def delete_empty_folders(
    folder_paths: list[str],
    to_recycle: bool = True,
    callback: Callable[[str, bool, str], None] | None = None,
    *,
    history: CleanupHistory | None = None,
) -> tuple[int, int, list[str]]:
    """Safely delete empty folders after re-checking they remain empty.

    Args:
        folder_paths: List of directory paths.
        to_recycle: If True, send to Recycle Bin; otherwise rmdir.
        callback: Optional callback(path, success, message)

    Returns:
        tuple of (deleted_count, failed_count, error_messages)
    """
    # Sort descending by length so deep children are removed before parents
    sorted_paths = sorted(folder_paths, key=len, reverse=True)
    deleted_count = 0
    failed_count = 0
    errors: list[str] = []
    destination = RECYCLE_DESTINATION if to_recycle else None

    def record(path, status, detail):
        if history is not None:
            history.add(path, status, detail, destination=destination)

    for path in sorted_paths:
        user_reason = user_protection_reason(path, recursive=True)
        if user_reason:
            failed_count += 1
            msg = f"{user_reason}: {path}"
            errors.append(msg)
            record(path, "보호", msg)
            if callback:
                callback(path, False, msg)
            continue

        if is_protected_dir(path):
            failed_count += 1
            msg = f"보호된 시스템 또는 저장소 폴더는 삭제할 수 없습니다: {path}"
            errors.append(msg)
            record(path, "보호", msg)
            if callback:
                callback(path, False, msg)
            continue

        # Re-verify folder is still empty.
        try:
            folder = Path(os.path.abspath(path))
            before = _check_folder_path(folder)
            entries = os.listdir(folder)
            if entries:
                failed_count += 1
                msg = f"폴더가 더 이상 비어있지 않아 안전을 위해 삭제를 건너뜁니다: {path}"
                errors.append(msg)
                record(path, "건너뜀", msg)
                if callback:
                    callback(path, False, msg)
                continue

            if fingerprint(_check_folder_path(folder)) != fingerprint(before):
                raise SafetyError("빈 폴더 확인 중 경로 또는 내용이 변경되었습니다.")
            if to_recycle:
                try:
                    recycle(folder)
                    deleted_count += 1
                    record(path, "성공", "휴지통 이동 완료")
                    if callback:
                        callback(path, True, "휴지통으로 이동되었습니다.")
                except Exception as e:
                    # Invariant: Never automatically fallback to permanent deletion (os.rmdir) when recycle fails
                    failed_count += 1
                    err_str = f"휴지통 이동 실패 (영구 삭제 대체 금지): {path} ({e})"
                    errors.append(err_str)
                    record(path, "보호" if isinstance(e, SafetyError) else "실패", err_str)
                    if callback:
                        callback(path, False, err_str)
            else:
                # Explicit rmdir only when to_recycle is explicitly False
                check_user_protection(path, recursive=True)
                os.rmdir(folder)
                deleted_count += 1
                record(path, "성공", "빈 폴더 삭제 완료")
                if callback:
                    callback(path, True, "삭제되었습니다.")
        except FileNotFoundError:
            record(path, "건너뜀", "폴더가 존재하지 않습니다.")
        except (OSError, SafetyError) as e:
            failed_count += 1
            err_str = f"폴더 접근 실패: {path} ({e})"
            errors.append(err_str)
            record(path, "보호" if isinstance(e, SafetyError) else "실패", err_str)
            if callback:
                callback(path, False, err_str)

    return deleted_count, failed_count, errors
