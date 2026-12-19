"""JY File Cleaner - Disk Space Analyzer.

Analyzes disk usage, top large files/folders, and file type distributions.
"""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional


@dataclass
class FileEntry:
    path: str
    size: int
    ext: str
    mtime: float


@dataclass
class FolderEntry:
    path: str
    size: int
    file_count: int


@dataclass
class ExtStat:
    ext: str
    count: int
    total_size: int
    percentage: float = 0.0


@dataclass
class DiskAnalysisResult:
    root_path: str
    total_files: int = 0
    total_size: int = 0
    top_files: List[FileEntry] = field(default_factory=list)
    top_folders: List[FolderEntry] = field(default_factory=list)
    ext_stats: List[ExtStat] = field(default_factory=list)
    scan_cancelled: bool = False
    error_count: int = 0


def analyze_disk(
    root_path: str | Path,
    max_items: int = 20,
    callback: Optional[Callable[[str, int, int], bool]] = None,
) -> DiskAnalysisResult:
    """Analyze disk usage under root_path.

    Args:
        root_path: Path to scan.
        max_items: Number of top files/folders to return.
        callback: Optional callback(current_path, scanned_files, scanned_bytes) -> bool.
                  If returns True, scan is cancelled.

    Returns:
        DiskAnalysisResult containing top files, top folders, and ext stats.
    """
    root = str(Path(root_path).resolve())
    result = DiskAnalysisResult(root_path=root)

    all_files: List[FileEntry] = []
    folder_sizes: Dict[str, int] = defaultdict(int)
    folder_file_counts: Dict[str, int] = defaultdict(int)
    ext_counts: Dict[str, int] = defaultdict(int)
    ext_sizes: Dict[str, int] = defaultdict(int)

    scanned_files = 0
    scanned_bytes = 0
    cancelled = False

    def on_walk_error(err: OSError) -> None:
        result.error_count += 1

    try:
        for dirpath, dirnames, filenames in os.walk(root, topdown=True, onerror=on_walk_error):
            if cancelled:
                break

            # Prune junctions and symlinks to prevent infinite loops and external leaks
            dirnames[:] = [
                d for d in dirnames
                if not os.path.isjunction(os.path.join(dirpath, d))
                and not os.path.islink(os.path.join(dirpath, d))
            ]

            current_dir_size = 0
            current_dir_files = 0

            for fname in filenames:
                fpath = os.path.join(dirpath, fname)
                try:
                    stat = os.stat(fpath, follow_symlinks=False)
                    size = stat.st_size
                    mtime = stat.st_mtime
                    ext = os.path.splitext(fname)[1].lower() or "(확장자 없음)"

                    entry = FileEntry(path=fpath, size=size, ext=ext, mtime=mtime)
                    all_files.append(entry)

                    ext_counts[ext] += 1
                    ext_sizes[ext] += size
                    scanned_files += 1
                    scanned_bytes += size
                    current_dir_size += size
                    current_dir_files += 1
                except (PermissionError, FileNotFoundError, OSError):
                    result.error_count += 1
                    continue

            # Update directory and ancestor directories size
            cur = dirpath
            while True:
                folder_sizes[cur] += current_dir_size
                folder_file_counts[cur] += current_dir_files
                if cur == root or os.path.dirname(cur) == cur:
                    break
                cur = os.path.dirname(cur)

            if callback and callback(dirpath, scanned_files, scanned_bytes):
                cancelled = True
                break

    except (PermissionError, FileNotFoundError, OSError):
        result.error_count += 1

    result.total_files = scanned_files
    result.total_size = scanned_bytes
    result.scan_cancelled = cancelled

    # Top large files
    all_files.sort(key=lambda x: x.size, reverse=True)
    result.top_files = all_files[:max_items]

    # Top large folders (excluding root itself if desired, or include subfolders)
    folder_entries = [
        FolderEntry(path=p, size=s, file_count=folder_file_counts[p])
        for p, s in folder_sizes.items()
        if p != root
    ]
    folder_entries.sort(key=lambda x: x.size, reverse=True)
    result.top_folders = folder_entries[:max_items]

    # Extension statistics
    ext_list: List[ExtStat] = []
    for ext, count in ext_counts.items():
        total_s = ext_sizes[ext]
        pct = (total_s / scanned_bytes * 100.0) if scanned_bytes > 0 else 0.0
        ext_list.append(ExtStat(ext=ext, count=count, total_size=total_s, percentage=round(pct, 2)))

    ext_list.sort(key=lambda x: x.total_size, reverse=True)
    result.ext_stats = ext_list

    return result
