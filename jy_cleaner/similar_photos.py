"""JY File Cleaner - Similar Photos Detector.

Uses Pillow-based dHash (difference perceptual hash) with EXIF transpose correction
and Hamming distance clustering to detect similar/burst photos.
"""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .cloud_sync import is_cloud_sync_path, is_cloud_file_online_only, get_cloud_protection_reason
from .core import is_system_or_runtime_protected
from .cache_manager import get_global_photo_cache

try:
    from PIL import Image, ImageOps
    PILLOW_AVAILABLE = True
except ImportError:
    PILLOW_AVAILABLE = False

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


@dataclass
class SimilarPhotoItem:
    path: str
    size: int
    mtime: float
    width: int = 0
    height: int = 0
    format: str = ""
    dhash: int = 0
    is_keep_candidate: bool = False
    keep_reason: str = ""
    is_cloud_sync: bool = False
    is_protected: bool = False
    protection_reason: str = ""
    vdhash: int = -1
    rgb4x4: bytes = b""


@dataclass
class SimilarPhotoGroup:
    group_id: str
    items: List[SimilarPhotoItem] = field(default_factory=list)
    similarity_pct: float = 100.0

    @property
    def total_wasted_size(self) -> int:
        if len(self.items) <= 1:
            return 0
        # Sum of non-keep items or sum of items excluding the largest
        sorted_sizes = sorted([it.size for it in self.items], reverse=True)
        return sum(sorted_sizes[1:])


@dataclass
class SimilarPhotoResult:
    groups: List[SimilarPhotoGroup] = field(default_factory=list)
    total_scanned: int = 0
    total_images_processed: int = 0
    error_count: int = 0
    skipped_cloud_stubs: int = 0
    cancelled: bool = False
    pillow_supported: bool = True


def compute_dhash(image_path: str, stat_info: Optional[os.stat_result] = None) -> Tuple[int, int, int, str]:
    """Compute 64-bit difference hash with persistent cache support, returning (dhash_int, width, height, format)."""
    if not PILLOW_AVAILABLE:
        raise RuntimeError("Pillow 라이브러리가 설치되어 있지 않습니다.")

    if stat_info is None:
        try:
            stat_info = os.stat(image_path)
        except OSError:
            pass

    if stat_info:
        photo_cache = get_global_photo_cache()
        cached = photo_cache.get(image_path, stat_info.st_size, stat_info.st_mtime_ns)
        if cached and photo_cache.get_extra(image_path, stat_info.st_size, stat_info.st_mtime_ns) is not None:
            dhash_val, w, h = cached
            ext = os.path.splitext(image_path)[1].upper().replace(".", "")
            return dhash_val, w, h, ext

    with Image.open(image_path) as img:
        fmt = img.format or ""
        # Auto-rotate according to EXIF Orientation tag
        img = ImageOps.exif_transpose(img)
        width, height = img.size

        rgb_img = img.convert("RGB")
        # Compact 4x4 RGB thumbnail (48 bytes) for Stage-2 color/layout verification
        small_rgb = rgb_img.resize((4, 4), Image.Resampling.BILINEAR).tobytes()

        # Convert to grayscale for horizontal (9x8) and vertical (8x9) dHash
        gray_base = rgb_img.convert("L")
        pixels = list(gray_base.resize((9, 8), Image.Resampling.LANCZOS).tobytes())

        # Compare adjacent pixels in each row
        diff = 0
        for row in range(8):
            row_offset = row * 9
            for col in range(8):
                left = pixels[row_offset + col]
                right = pixels[row_offset + col + 1]
                if left > right:
                    diff |= 1 << (row * 8 + col)

        v_pixels = list(gray_base.resize((8, 9), Image.Resampling.LANCZOS).tobytes())
        v_diff = 0
        for row in range(8):
            row_offset = row * 8
            for col in range(8):
                if v_pixels[row_offset + col] > v_pixels[row_offset + 8 + col]:
                    v_diff |= 1 << (row * 8 + col)

        if stat_info:
            get_global_photo_cache().put(
                image_path, stat_info.st_size, stat_info.st_mtime_ns,
                diff, width, height, vdhash=v_diff, rgb4x4=small_rgb.hex(),
            )

        return diff, width, height, fmt


def hamming_distance(hash1: int, hash2: int) -> int:
    """Return number of differing bits between two 64-bit hashes (0 to 64)."""
    return (hash1 ^ hash2).bit_count()


def select_best_photo_retention(items: List[SimilarPhotoItem]) -> None:
    """Score photos in a group to recommend the best quality original with cloud protection.

    Heuristics:
    1. Cloud-synced photos (OneDrive, Dropbox, etc.) MUST NEVER be suggested for deletion.
    2. Higher pixel resolution (width * height).
    3. Higher file size (less compressed / more detail).
    4. Better format (PNG / WebP lossless over heavily compressed JPEG).
    5. Established path (not in temporary / copy).
    """
    if not items:
        return

    # Mark cloud sync photos and system/runtime protected photos
    for item in items:
        if is_cloud_sync_path(item.path):
            item.is_cloud_sync = True
            item.is_protected = True
            item.protection_reason = get_cloud_protection_reason(item.path)
        else:
            is_sys, sys_reason = is_system_or_runtime_protected(item.path)
            if is_sys:
                item.is_protected = True
                item.protection_reason = sys_reason

    protected_items = [it for it in items if it.is_cloud_sync or it.is_protected]
    if len(protected_items) == len(items):
        for it in items:
            it.is_keep_candidate = True
            it.keep_reason = f"해상도 기준 보존 제안 ({it.width}x{it.height}, {it.protection_reason})"
        return

    if protected_items:
        for p_it in protected_items:
            p_it.is_keep_candidate = True
            p_it.keep_reason = f"보존 제안 ({p_it.width}x{p_it.height}, {p_it.protection_reason})"
        for l_it in items:
            if not l_it.is_cloud_sync and not l_it.is_protected:
                l_it.is_keep_candidate = False
                l_it.keep_reason = f"유사 사진 ({l_it.width}x{l_it.height}, 직접 확인 필요)"
        return

    def photo_score(item: SimilarPhotoItem) -> tuple[int, int, int, float]:
        resolution = item.width * item.height
        fmt_bonus = 10 if item.format in ("PNG", "WEBP") else 0
        penalties = 0
        plower = item.path.lower()
        if any(bad in plower for bad in ["temp", "cache", "복사본", "(1)", "copy"]):
            penalties -= 500000

        # Higher is better, so negate for ascending sort
        total_score = resolution + (item.size // 10) + (fmt_bonus * 10000) + penalties
        return (-total_score, -item.size, -int(item.mtime))

    sorted_items = sorted(items, key=photo_score)
    best = sorted_items[0]

    for item in items:
        if item.path == best.path:
            item.is_keep_candidate = True
            item.keep_reason = f"해상도 기준 보존 제안 ({item.width}x{item.height}, 사용자 검토 권장)"
        else:
            item.is_keep_candidate = False
            item.keep_reason = f"유사 사진 ({item.width}x{item.height}, 직접 확인 필요)"


def find_similar_photos(
    root_paths: List[str | Path],
    max_hamming_distance: int = 5,  # <= 5 means ~92%+ visual similarity
    callback: Optional[Callable[[str, int, int], bool]] = None,
) -> SimilarPhotoResult:
    """Scan root_paths for visually similar photos using dHash."""
    result = SimilarPhotoResult(pillow_supported=PILLOW_AVAILABLE)
    if not PILLOW_AVAILABLE:
        return result

    photo_entries: List[SimilarPhotoItem] = []
    cancelled = False

    # Collect photo files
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
                result.total_scanned += 1
                ext = os.path.splitext(fname)[1].lower()
                is_photo = ext in PHOTO_EXTS

                if is_photo:
                    fpath = os.path.join(dirpath, fname)
                    if is_cloud_file_online_only(fpath):
                        result.skipped_cloud_stubs += 1
                        continue

                    try:
                        stat = os.stat(fpath, follow_symlinks=False)
                        if stat.st_size >= 100:  # Skip degenerate files
                            dhash_val, w, h, fmt = compute_dhash(fpath, stat_info=stat)
                            extra = get_global_photo_cache().get_extra(fpath, stat.st_size, stat.st_mtime_ns)
                            vd_val, rgb_val = extra if extra else (-1, b"")
                            entry = SimilarPhotoItem(
                                path=fpath,
                                size=stat.st_size,
                                mtime=stat.st_mtime,
                                width=w,
                                height=h,
                                format=fmt,
                                dhash=dhash_val,
                                vdhash=vd_val,
                                rgb4x4=rgb_val,
                            )
                            photo_entries.append(entry)
                            result.total_images_processed += 1
                    except Exception:
                        result.error_count += 1

                # Notify periodically during directory traversal or on photo processed
                if callback and (result.total_scanned % 100 == 0 or is_photo):
                    msg = f"사진 지각 해시(dHash) 분석 중 ({result.total_images_processed:,}장 분석, {result.total_scanned:,}개 파일 검사)..."
                    if callback(msg, result.total_images_processed, result.total_scanned):
                        cancelled = True
                        break

    if cancelled:
        result.cancelled = True
        return result

    if callback:
        callback(f"유사도 해밍 거리 클러스터링 계산 중 (분석된 {len(photo_entries):,}장)...", len(photo_entries), len(photo_entries))

    # Deterministic order regardless of OS traversal or root_paths ordering
    photo_entries.sort(key=lambda e: os.path.normcase(os.path.abspath(e.path)))

    # Cluster photos by Hamming distance using iterative Disjoint Set (Union-Find with rank + path compression)
    n = len(photo_entries)
    parent = list(range(n))
    rank = [0] * n

    def find(i: int) -> int:
        root = i
        while parent[root] != root:
            root = parent[root]
        while parent[i] != root:
            nxt = parent[i]
            parent[i] = root
            i = nxt
        return root

    def union(i: int, j: int) -> None:
        root_i = find(i)
        root_j = find(j)
        if root_i != root_j:
            if rank[root_i] < rank[root_j]:
                parent[root_i] = root_j
            elif rank[root_i] > rank[root_j]:
                parent[root_j] = root_i
            else:
                parent[root_j] = root_i
                rank[root_i] += 1

    def _pair_passes_stage2(i: int, j: int, ri: int, rj: int) -> bool:
        """2nd-stage vertical dHash + 4x4 RGB verification and anti-chaining guard."""
        ei, ej = photo_entries[i], photo_entries[j]
        if ei.vdhash >= 0 and ej.vdhash >= 0:
            if (ei.vdhash ^ ej.vdhash).bit_count() > 10:
                return False
        if len(ei.rgb4x4) == 48 and len(ej.rgb4x4) == 48:
            if sum(abs(a - b) for a, b in zip(ei.rgb4x4, ej.rgb4x4)) > 28 * 48:
                return False
        # Anti-chaining: cluster representatives must also remain close
        eri, erj = photo_entries[ri], photo_entries[rj]
        if (eri.dhash ^ erj.dhash).bit_count() > max_hamming_distance + 2:
            return False
        if len(eri.rgb4x4) == 48 and len(erj.rgb4x4) == 48:
            if sum(abs(a - b) for a, b in zip(eri.rgb4x4, erj.rgb4x4)) > 35 * 48:
                return False
        return True

    # Multi-index hashing (Pigeonhole Principle): for distance <= d, at least 1 of (d+1) disjoint bit-bands must match.
    if 0 <= max_hamming_distance <= 15 and n > 64:
        num_bands = max_hamming_distance + 1
        base_w = 64 // num_bands
        rem = 64 % num_bands
        offset = 0
        for b in range(num_bands):
            if callback and callback(f"유사도 클러스터링 계산 중 ({b + 1}/{num_bands})...", b, num_bands):
                cancelled = True
                break
            w = base_w + (1 if b < rem else 0)
            mask = (1 << w) - 1
            buckets: Dict[int, List[int]] = defaultdict(list)
            for idx in range(n):
                key_band = (photo_entries[idx].dhash >> offset) & mask
                buckets[key_band].append(idx)
            offset += w

            for members in buckets.values():
                if len(members) < 2:
                    continue
                for a_pos in range(len(members)):
                    i = members[a_pos]
                    h1 = photo_entries[i].dhash
                    for b_pos in range(a_pos + 1, len(members)):
                        j = members[b_pos]
                        ri, rj = find(i), find(j)
                        if ri == rj:
                            continue
                        if (h1 ^ photo_entries[j].dhash).bit_count() <= max_hamming_distance and _pair_passes_stage2(i, j, ri, rj):
                            union(i, j)
    else:
        for i in range(n):
            h1 = photo_entries[i].dhash
            for j in range(i + 1, n):
                ri, rj = find(i), find(j)
                if ri == rj:
                    continue
                if (h1 ^ photo_entries[j].dhash).bit_count() <= max_hamming_distance and _pair_passes_stage2(i, j, ri, rj):
                    union(i, j)

    if cancelled:
        result.cancelled = True
        return result

    # Group clusters
    clusters: Dict[int, List[SimilarPhotoItem]] = defaultdict(list)
    for i in range(n):
        root_lead = find(i)
        clusters[root_lead].append(photo_entries[i])

    # Form SimilarPhotoGroup list
    group_idx = 1
    for _, group_items in clusters.items():
        if len(group_items) > 1:
            select_best_photo_retention(group_items)
            # Calculate average similarity (exact pairwise for <= 100 items; representative-based O(K) for large clusters)
            dists = []
            if len(group_items) <= 100:
                for a in range(len(group_items)):
                    for b in range(a + 1, len(group_items)):
                        dists.append((group_items[a].dhash ^ group_items[b].dhash).bit_count())
            else:
                ref_hash = next((it.dhash for it in group_items if it.is_keep_candidate), group_items[0].dhash)
                for it in group_items:
                    if it.dhash != ref_hash:
                        dists.append((ref_hash ^ it.dhash).bit_count())
            avg_dist = sum(dists) / len(dists) if dists else 0
            sim_pct = round((1.0 - (avg_dist / 64.0)) * 100.0, 1)

            group = SimilarPhotoGroup(
                group_id=f"SIM-{group_idx:04d}",
                items=group_items,
                similarity_pct=sim_pct,
            )
            result.groups.append(group)
            group_idx += 1

    get_global_photo_cache().save()
    return result
