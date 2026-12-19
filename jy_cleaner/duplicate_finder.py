"""JY File Cleaner - Complete Duplicate Finder.

High-performance 3-stage duplicate detection (Size -> Prefix Hash -> Full SHA-256)
with specialized filters for General Files, Photos, and Videos, plus Smart Retention Rules.
"""

from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from .cloud_sync import is_cloud_sync_path, is_cloud_file_online_only, get_cloud_protection_reason
from .cache_manager import get_global_hash_cache
from .core import is_system_or_runtime_protected

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".tif", ".heic"}
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".3gp"}


@dataclass
class DuplicateItem:
    path: str
    size: int
    mtime: float
    sha256: str = ""
    is_keep_candidate: bool = False
    keep_reason: str = ""
    is_cloud_sync: bool = False
    is_protected: bool = False
    protection_reason: str = ""


@dataclass
class DuplicateGroup:
    group_id: str
    size: int
    sha256: str
    items: List[DuplicateItem] = field(default_factory=list)

    @property
    def cleanable_items(self) -> List[DuplicateItem]:
        """Items that can actually be cleaned (not keep candidate, not cloud sync, not protected)."""
        return [it for it in self.items if not it.is_keep_candidate and not it.is_cloud_sync and not it.is_protected]

    @property
    def cleanable_wasted_size(self) -> int:
        """Actual space that can be reclaimed by cleaning un-protected duplicate copies."""
        return self.size * len(self.cleanable_items)

    @property
    def total_wasted_size(self) -> int:
        """Space that can be freed by keeping 1 item and deleting duplicates, excluding cloud/protected items."""
        cleanable = self.cleanable_items
        if cleanable or any(it.is_keep_candidate or it.is_cloud_sync or it.is_protected for it in self.items):
            return self.size * len(cleanable)
        if len(self.items) > 1:
            return self.size * (len(self.items) - 1)
        return 0


@dataclass
class DuplicateScanResult:
    groups: List[DuplicateGroup] = field(default_factory=list)
    total_scanned_files: int = 0
    total_duplicate_files: int = 0
    total_reclaimable_bytes: int = 0
    cleanable_files_count: int = 0
    protected_files_count: int = 0
    error_count: int = 0
    skipped_cloud_stubs: int = 0
    cancelled: bool = False


def compute_quick_hash(filepath: str, prefix_size: int = 4096, stat_info: Optional[os.stat_result] = None) -> str:
    """Compute MD5 of the first prefix_size bytes with cache support."""
    if stat_info is None:
        try:
            stat_info = os.stat(filepath)
        except OSError:
            pass

    if stat_info:
        cached = get_global_hash_cache().get(filepath, stat_info.st_size, stat_info.st_mtime_ns)
        if cached and cached[0]:
            return cached[0]

    hasher = hashlib.md5()
    with open(filepath, "rb") as f:
        chunk = f.read(prefix_size)
        hasher.update(chunk)
    qhash = hasher.hexdigest()

    if stat_info:
        get_global_hash_cache().put(filepath, stat_info.st_size, stat_info.st_mtime_ns, quick_hash=qhash)
    return qhash


def compute_full_sha256(
    filepath: str,
    chunk_size: int = 65536,
    callback: Optional[Callable[[int], bool]] = None,
    stat_info: Optional[os.stat_result] = None,
) -> str:
    """Compute full SHA-256 hash of a file with persistent cache support."""
    if stat_info is None:
        try:
            stat_info = os.stat(filepath)
        except OSError:
            pass

    if stat_info:
        cached = get_global_hash_cache().get(filepath, stat_info.st_size, stat_info.st_mtime_ns)
        if cached and cached[1]:
            return cached[1]

    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
            if callback and callback(len(chunk)):
                return ""
    full_sha = hasher.hexdigest()

    if stat_info:
        get_global_hash_cache().put(filepath, stat_info.st_size, stat_info.st_mtime_ns, sha256=full_sha)
    return full_sha


def select_best_retention(items: List[DuplicateItem]) -> None:
    """Smartly score and select best retention candidate among duplicates with strict cloud protection.

    Rules:
    1. Cloud-synced files (OneDrive, Dropbox, etc.) MUST NEVER be auto-selected for deletion.
       If any cloud item exists, it is marked as protected retention candidate.
    2. If all items in a group are cloud-synced, ALL items are preserved (none selectable for deletion).
    3. Prefer files not in temp/cache/download subfolders.
    4. Prefer shallower path depth.
    5. Prefer shorter filename without copy indicators (' (1)', ' - 복사본', 'copy').
    6. Prefer oldest established date.
    """
    if not items:
        return

    # First classify cloud sync and system/runtime protected status
    for item in items:
        if is_cloud_sync_path(item.path):
            item.is_cloud_sync = True
            item.is_protected = True
            item.protection_reason = get_cloud_protection_reason(item.path)
            continue
        is_prot, prot_reason = is_system_or_runtime_protected(item.path)
        if is_prot:
            item.is_protected = True
            item.protection_reason = prot_reason

    protected_items = [it for it in items if it.is_cloud_sync or it.is_protected]
    cleanable_items = [it for it in items if not it.is_cloud_sync and not it.is_protected]

    if len(protected_items) == len(items):
        # All items are in protected or cloud storage: preserve ALL, never auto-delete any
        for it in items:
            it.is_keep_candidate = True
            it.keep_reason = f"보존 권장 ({it.protection_reason})"
        return

    if protected_items:
        # Some are protected/cloud, some are cleanable local
        for p_it in protected_items:
            p_it.is_keep_candidate = True
            p_it.keep_reason = f"보존 원본 ({p_it.protection_reason})"
        for c_it in cleanable_items:
            c_it.is_keep_candidate = False
            c_it.keep_reason = "중복 사본 (로컬 정리 대상 검토)"
        return

    # Standard pure local items heuristic
    def score(item: DuplicateItem) -> tuple[int, int, int, float]:
        path_lower = item.path.lower()
        penalties = 0
        if any(bad in path_lower for bad in ["temp", "tmp", "cache", "다운로드", "downloads"]):
            penalties += 50
        if any(bad in path_lower for bad in ["복사본", "copy", "(1)", "(2)", "(3)"]):
            penalties += 30

        depth = item.path.count(os.sep)
        name_len = len(os.path.basename(item.path))
        return (penalties, depth, name_len, item.mtime)

    sorted_items = sorted(items, key=score)
    best = sorted_items[0]

    for item in items:
        if item.path == best.path:
            item.is_keep_candidate = True
            item.keep_reason = "추천 원본 (안전한 보존 위치 및 원본 명칭 기준)"
        else:
            item.is_keep_candidate = False
            item.keep_reason = "중복 사본 (정리 대상 검토)"


def find_duplicates(
    root_paths: List[str | Path],
    mode: str = "all",  # "all", "photo", "video"
    min_size: int = 1,
    callback: Optional[Callable[[str, int, int], bool]] = None,
) -> DuplicateScanResult:
    """Find exact duplicates across root paths with 3-stage hashing."""
    result = DuplicateScanResult()

    # Stage 1: Group by file size
    size_map: Dict[int, List[str]] = defaultdict(list)
    cancelled = False

    target_exts: Optional[Set[str]] = None
    if mode == "photo":
        target_exts = PHOTO_EXTS
    elif mode == "video":
        target_exts = VIDEO_EXTS

    for root in root_paths:
        r_str = str(Path(root).resolve())
        if cancelled:
            break
        if not os.path.exists(r_str):
            continue

        for dirpath, _, filenames in os.walk(r_str):
            if cancelled:
                break
            for fname in filenames:
                result.total_scanned_files += 1
                ext = os.path.splitext(fname)[1].lower()
                is_target = not target_exts or ext in target_exts

                if is_target:
                    fpath = os.path.join(dirpath, fname)
                    if is_cloud_file_online_only(fpath):
                        # Avoid trigger network download of online-only cloud files
                        result.skipped_cloud_stubs += 1
                        continue

                    try:
                        stat = os.stat(fpath, follow_symlinks=False)
                        if stat.st_size >= min_size:
                            size_map[stat.st_size].append(fpath)
                    except (PermissionError, FileNotFoundError, OSError):
                        result.error_count += 1

                # Notify periodically or for each target
                if callback and (result.total_scanned_files % 100 == 0 or is_target):
                    if callback(f"파일 탐색 및 크기 분류 중 ({result.total_scanned_files:,}개 검사, 후보 {len(size_map):,}개)...", result.total_scanned_files, len(size_map)):
                        cancelled = True
                        break

    if cancelled:
        result.cancelled = True
        return result

    # Potential duplicates must share the same size
    candidates_by_size = {sz: paths for sz, paths in size_map.items() if len(paths) > 1}

    # Stage 2: Quick Prefix Hash
    prefix_map: Dict[Tuple[int, str], List[str]] = defaultdict(list)
    total_prefix_candidates = sum(len(paths) for paths in candidates_by_size.values())
    processed_count = 0

    for sz, paths in candidates_by_size.items():
        if cancelled:
            break
        for fpath in paths:
            try:
                qhash = compute_quick_hash(fpath)
                prefix_map[(sz, qhash)].append(fpath)
                processed_count += 1
            except (PermissionError, FileNotFoundError, OSError):
                result.error_count += 1
                continue

            if callback and callback(f"부분 해시 대조 중 ({processed_count:,}/{total_prefix_candidates:,})...", processed_count, total_prefix_candidates):
                cancelled = True
                break

    if cancelled:
        result.cancelled = True
        return result

    candidates_by_prefix = {k: paths for k, paths in prefix_map.items() if len(paths) > 1}

    # Stage 3: Full SHA-256 Hash
    sha_map: Dict[Tuple[int, str], List[str]] = defaultdict(list)
    total_sha_candidates = sum(len(paths) for paths in candidates_by_prefix.values())
    sha_processed = 0

    for (sz, _), paths in candidates_by_prefix.items():
        if cancelled:
            break
        for fpath in paths:
            try:
                full_sha = compute_full_sha256(fpath)
                if not full_sha:
                    cancelled = True
                    break
                sha_map[(sz, full_sha)].append(fpath)
                sha_processed += 1
            except (PermissionError, FileNotFoundError, OSError):
                result.error_count += 1
                continue

            if callback and callback(f"정밀 SHA-256 대조 중 ({sha_processed:,}/{total_sha_candidates:,})...", sha_processed, total_sha_candidates):
                cancelled = True
                break

    if cancelled:
        result.cancelled = True
        return result

    # Form duplicate groups
    group_idx = 1
    for (sz, full_sha), paths in sha_map.items():
        if len(paths) < 2:
            continue

        items: List[DuplicateItem] = []
        for p in paths:
            try:
                stat = os.stat(p)
                items.append(DuplicateItem(path=p, size=sz, mtime=stat.st_mtime, sha256=full_sha))
            except OSError:
                continue

        if len(items) >= 2:
            select_best_retention(items)
            group = DuplicateGroup(
                group_id=f"DUP-{group_idx:04d}",
                size=sz,
                sha256=full_sha,
                items=items,
            )
            result.groups.append(group)
            result.total_duplicate_files += len(items)
            result.total_reclaimable_bytes += group.total_wasted_size
            result.cleanable_files_count += len(group.cleanable_items)
            result.protected_files_count += sum(1 for it in items if it.is_cloud_sync or it.is_protected)
            group_idx += 1

    # Persist updated hash cache
    get_global_hash_cache().save()
    return result
