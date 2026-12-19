"""JY File Cleaner - Batch Renamer.

Provides safe multi-rule batch file renaming with preview,
Windows invalid character checks, and conflict avoidance.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .cloud_sync import is_cloud_sync_path
from .core import check_user_protection, is_link

INVALID_WIN_CHARS = re.compile(r'[\\/:*?"<>|]')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


@dataclass
class RenamePlanItem:
    original_path: str
    original_name: str
    new_name: str
    target_path: str
    is_changed: bool
    is_conflict: bool = False
    conflict_reason: str = ""


@dataclass
class RenameOptions:
    find_str: str = ""
    replace_str: str = ""
    prefix: str = ""
    suffix: str = ""
    add_numbering: bool = False
    start_number: int = 1
    number_digits: int = 2
    case_mode: str = "none"  # "none", "lower", "upper", "title"
    preserve_ext: bool = True


def sanitize_filename(filename: str) -> str:
    """Replace Windows forbidden filename characters with underscore."""
    return INVALID_WIN_CHARS.sub("_", filename).strip()


def build_rename_plan(
    file_paths: List[str],
    options: RenameOptions,
) -> List[RenamePlanItem]:
    """Build a dry-run preview of rename actions with collision checking."""
    plan: List[RenamePlanItem] = []
    used_target_paths_norm: set[str] = set()

    for idx, path in enumerate(file_paths):
        dirpath = os.path.dirname(path)
        orig_name = os.path.basename(path)

        if options.preserve_ext:
            base, ext = os.path.splitext(orig_name)
        else:
            base, ext = orig_name, ""

        name_part = base

        # 1. String Replace
        if options.find_str:
            name_part = name_part.replace(options.find_str, options.replace_str)

        # 2. Case Mode
        if options.case_mode == "lower":
            name_part = name_part.lower()
        elif options.case_mode == "upper":
            name_part = name_part.upper()
        elif options.case_mode == "title":
            name_part = name_part.title()

        # 3. Prefix & Suffix
        name_part = f"{options.prefix}{name_part}{options.suffix}"

        # 4. Numbering
        if options.add_numbering:
            cur_num = options.start_number + idx
            num_str = f"{cur_num:0{options.number_digits}d}"
            name_part = f"{name_part}_{num_str}"

        # Sanitize
        clean_base = sanitize_filename(name_part).rstrip(". ")
        new_name = f"{clean_base}{ext}"
        new_target_path = os.path.join(dirpath, new_name)
        norm_target = os.path.normcase(os.path.abspath(new_target_path))
        norm_orig = os.path.normcase(os.path.abspath(path))

        is_changed = (orig_name != new_name)
        is_conflict = False
        conflict_reason = ""

        # Check cloud sync, reserved names, path length, and collisions
        if not is_changed:
            # File is unchanged: normal retention, never in conflict
            is_conflict = False
            conflict_reason = ""
        else:
            stem_upper = os.path.splitext(new_name)[0].upper()
            if is_cloud_sync_path(path):
                is_conflict = True
                conflict_reason = "클라우드 동기화 보호 파일은 이름을 변경할 수 없습니다."
            elif not clean_base or not new_name.strip():
                is_conflict = True
                conflict_reason = "유효하지 않은 빈 파일명입니다."
            elif stem_upper in WINDOWS_RESERVED_NAMES:
                is_conflict = True
                conflict_reason = f"Windows 예약 이름({stem_upper})은 사용할 수 없습니다."
            elif len(os.path.abspath(new_target_path)) > 250:
                is_conflict = True
                conflict_reason = "전체 파일 경로가 Windows 제한 길이(250자)를 초과합니다."
            elif os.path.exists(new_target_path) and norm_target != norm_orig:
                is_conflict = True
                conflict_reason = "동일한 이름의 다른 파일이 이미 디스크에 존재합니다."
            elif norm_target in used_target_paths_norm:
                is_conflict = True
                conflict_reason = "이번 변경 계획 내에서 다른 파일과 이름이 중복됩니다."

        used_target_paths_norm.add(norm_target)
        plan.append(
            RenamePlanItem(
                original_path=path,
                original_name=orig_name,
                new_name=new_name,
                target_path=new_target_path,
                is_changed=is_changed,
                is_conflict=is_conflict,
                conflict_reason=conflict_reason,
            )
        )

    return plan


def execute_rename_plan(
    plan: List[RenamePlanItem],
    callback: Optional[Callable[[RenamePlanItem, bool, str], None]] = None,
) -> Tuple[int, int, List[str]]:
    """Execute rename plan safely, skipping conflicts and verifying pre-conditions."""
    success_count = 0
    fail_count = 0
    errors: List[str] = []

    for item in plan:
        if not item.is_changed:
            continue

        if item.is_conflict:
            fail_count += 1
            msg = f"충돌/보호로 인해 건너뜀: {item.original_name} -> {item.new_name} ({item.conflict_reason})"
            errors.append(msg)
            if callback:
                callback(item, False, msg)
            continue

        # Revalidate immediately before rename
        if is_cloud_sync_path(item.original_path):
            fail_count += 1
            msg = f"클라우드 동기화 보호로 이름 변경 차단: {item.original_path}"
            errors.append(msg)
            if callback:
                callback(item, False, msg)
            continue

        if not os.path.lexists(item.original_path):
            fail_count += 1
            msg = f"원본 파일이 존재하지 않습니다: {item.original_path}"
            errors.append(msg)
            if callback:
                callback(item, False, msg)
            continue

        try:
            st = os.lstat(item.original_path)
            if is_link(st):
                fail_count += 1
                msg = f"심볼릭 링크 파일은 이름을 변경할 수 없습니다: {item.original_path}"
                errors.append(msg)
                if callback:
                    callback(item, False, msg)
                continue

            norm_orig = os.path.normcase(os.path.abspath(item.original_path))
            norm_tgt = os.path.normcase(os.path.abspath(item.target_path))
            if os.path.exists(item.target_path) and norm_orig != norm_tgt:
                fail_count += 1
                msg = f"대상 파일명이 이미 존재하여 덮어쓰기를 차단했습니다: {item.target_path}"
                errors.append(msg)
                if callback:
                    callback(item, False, msg)
                continue

            check_user_protection(item.original_path, recursive=True)
            check_user_protection(item.target_path, recursive=True)
            os.rename(item.original_path, item.target_path)
            success_count += 1
            if callback:
                callback(item, True, "변경 성공")
        except Exception as e:
            fail_count += 1
            err_msg = f"변경 실패: {item.original_name} ({e})"
            errors.append(err_msg)
            if callback:
                callback(item, False, err_msg)

    return success_count, fail_count, errors
