"""JY File Cleaner - Folder & ZIP Backup Comparator.

Compares two folders or a ZIP backup against a folder to classify items into:
IDENTICAL, MODIFIED, MISSING, and NEW_IN_TARGET.
"""

from __future__ import annotations

import hashlib
import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple


@dataclass
class DiffEntry:
    rel_path: str
    status: str  # "IDENTICAL", "MODIFIED", "MISSING", "NEW_IN_TARGET"
    source_size: int = 0
    source_mtime: float = 0.0
    target_size: int = 0
    target_mtime: float = 0.0
    detail: str = ""


@dataclass
class FolderDiffResult:
    source_path: str
    target_path: str
    entries: List[DiffEntry] = field(default_factory=list)
    identical_count: int = 0
    modified_count: int = 0
    missing_count: int = 0
    new_in_target_count: int = 0
    error_count: int = 0
    cancelled: bool = False


def _hash_file_head_tail(filepath: str) -> Optional[str]:
    """Compute fast hash of head + tail for content check. Returns None on read error."""
    try:
        hasher = hashlib.md5()
        sz = os.path.getsize(filepath)
        with open(filepath, "rb") as f:
            if sz <= 16384:
                hasher.update(f.read())
            else:
                hasher.update(f.read(8192))
                f.seek(sz - 8192)
                hasher.update(f.read(8192))
        return hasher.hexdigest()
    except Exception:
        return None


def compare_folders(
    source_path: str | Path,
    target_path: str | Path,
    check_content_hash: bool = True,
    callback: Optional[Callable[[str, int], bool]] = None,
) -> FolderDiffResult:
    """Compare two directory trees or a ZIP file against a target folder."""
    src_str = str(Path(source_path).resolve())
    tgt_str = str(Path(target_path).resolve())

    result = FolderDiffResult(source_path=src_str, target_path=tgt_str)
    cancelled = False

    # Check if source is a ZIP archive
    is_source_zip = zipfile.is_zipfile(src_str)

    src_files: Dict[str, Tuple[int, float]] = {}

    if is_source_zip:
        try:
            total_uncompressed = 0
            with zipfile.ZipFile(src_str, "r") as zf:
                for zinfo in zf.infolist():
                    if zinfo.is_dir():
                        continue
                    # Detect dangerous Zip Slip paths (absolute or parent traversal)
                    raw_name = zinfo.filename.replace("\\", "/")
                    if raw_name.startswith("/") or ".." in raw_name.split("/") or ":" in raw_name:
                        result.error_count += 1
                        continue
                    # Detect encrypted or extreme zip-bomb entries
                    total_uncompressed += zinfo.file_size
                    if total_uncompressed > 50 * 1024 * 1024 * 1024:  # 50 GiB guard
                        result.error_count += 1
                        break
                    if zinfo.flag_bits & 0x1:
                        result.error_count += 1
                    norm_name = os.path.normpath(zinfo.filename)
                    src_files[norm_name] = (zinfo.file_size, 0.0)
        except Exception:
            result.error_count += 1
            return result
    else:
        if not os.path.isdir(src_str):
            result.error_count += 1
            return result

        for dirpath, _, filenames in os.walk(src_str):
            if cancelled:
                break
            for fname in filenames:
                fpath = os.path.join(dirpath, fname)
                rel = os.path.relpath(fpath, src_str)
                try:
                    stat = os.stat(fpath)
                    src_files[rel] = (stat.st_size, stat.st_mtime)
                except OSError:
                    result.error_count += 1
                    continue

                if callback and callback("기준 폴더 분석 중...", len(src_files)):
                    cancelled = True
                    break

    if cancelled:
        result.cancelled = True
        return result

    # Scan Target folder
    tgt_files: Dict[str, Tuple[int, float]] = {}
    if os.path.isdir(tgt_str):
        for dirpath, _, filenames in os.walk(tgt_str):
            if cancelled:
                break
            for fname in filenames:
                fpath = os.path.join(dirpath, fname)
                rel = os.path.relpath(fpath, tgt_str)
                try:
                    stat = os.stat(fpath)
                    tgt_files[rel] = (stat.st_size, stat.st_mtime)
                except OSError:
                    result.error_count += 1
                    continue

                if callback and callback("비교 대상 폴더 분석 중...", len(tgt_files)):
                    cancelled = True
                    break

    if cancelled:
        result.cancelled = True
        return result

    all_keys = sorted(set(src_files.keys()).union(tgt_files.keys()))
    processed = 0

    for rel in all_keys:
        if cancelled:
            break
        processed += 1

        in_src = rel in src_files
        in_tgt = rel in tgt_files

        if in_src and not in_tgt:
            sz, mt = src_files[rel]
            result.entries.append(
                DiffEntry(
                    rel_path=rel,
                    status="MISSING",
                    source_size=sz,
                    source_mtime=mt,
                    detail="대상 폴더에 없음 (백업 필요)",
                )
            )
            result.missing_count += 1
        elif not in_src and in_tgt:
            sz, mt = tgt_files[rel]
            result.entries.append(
                DiffEntry(
                    rel_path=rel,
                    status="NEW_IN_TARGET",
                    target_size=sz,
                    target_mtime=mt,
                    detail="대상 폴더에만 새로 추가된 파일",
                )
            )
            result.new_in_target_count += 1
        else:
            # Both exist
            s_sz, s_mt = src_files[rel]
            t_sz, t_mt = tgt_files[rel]

            if s_sz != t_sz:
                result.entries.append(
                    DiffEntry(
                        rel_path=rel,
                        status="MODIFIED",
                        source_size=s_sz,
                        source_mtime=s_mt,
                        target_size=t_sz,
                        target_mtime=t_mt,
                        detail=f"크기 불일치 ({s_sz:,} B != {t_sz:,} B)",
                    )
                )
                result.modified_count += 1
            else:
                # Same size. If not zip and content hash requested:
                is_identical = True
                read_failed = False
                if check_content_hash and not is_source_zip:
                    s_real = os.path.join(src_str, rel)
                    t_real = os.path.join(tgt_str, rel)
                    h_src = _hash_file_head_tail(s_real)
                    h_tgt = _hash_file_head_tail(t_real)
                    if h_src is None or h_tgt is None:
                        read_failed = True
                        is_identical = False
                    elif h_src != h_tgt:
                        is_identical = False

                if read_failed:
                    result.entries.append(
                        DiffEntry(
                            rel_path=rel,
                            status="MODIFIED",
                            source_size=s_sz,
                            source_mtime=s_mt,
                            target_size=t_sz,
                            target_mtime=t_mt,
                            detail="비교 실패 (파일 읽기 오류 · 동일 여부 확인 불가)",
                        )
                    )
                    result.error_count += 1
                elif is_identical:
                    result.entries.append(
                        DiffEntry(
                            rel_path=rel,
                            status="IDENTICAL",
                            source_size=s_sz,
                            source_mtime=s_mt,
                            target_size=t_sz,
                            target_mtime=t_mt,
                            detail="완전 일치",
                        )
                    )
                    result.identical_count += 1
                else:
                    result.entries.append(
                        DiffEntry(
                            rel_path=rel,
                            status="MODIFIED",
                            source_size=s_sz,
                            source_mtime=s_mt,
                            target_size=t_sz,
                            target_mtime=t_mt,
                            detail="내용 변경 감지",
                        )
                    )
                    result.modified_count += 1

        if callback and callback(f"대조 중 ({processed}/{len(all_keys)})", processed):
            cancelled = True
            break

    result.cancelled = cancelled
    return result
