"""JY File Cleaner - Local Cache Manager for Hash & Image Metadata.

Persists SHA-256 and photo perceptual dHash results in %LOCALAPPDATA%\\JY_File_Cleaner\\cache\\
to dramatically speed up repeat scans without re-reading gigabytes of unchanged files.
Cache invalidation is strictly tied to high-resolution mtime_ns and file size.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Dict, Optional, Tuple


def get_cache_dir() -> Path:
    """Return local application data cache directory for JY File Cleaner."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data and os.path.isdir(local_app_data):
        base = Path(local_app_data) / "JY_File_Cleaner" / "cache"
    else:
        base = Path.home() / ".jy_cleaner" / "cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


class HashCache:
    """Thread-safe persistent cache for file hashes (quick hash, SHA-256)."""

    def __init__(self, filename: str = "duplicate_hash_cache.json"):
        self.cache_file = get_cache_dir() / filename
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._dirty_count = 0
        self._last_prune_time = time.monotonic()
        self._load()

    def _load(self):
        if not self.cache_file.exists():
            return
        try:
            with open(self.cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    self._entries = data
        except Exception:
            self._entries = {}

    def get(self, path: str, size: int, mtime_ns: int) -> Optional[Tuple[str, str]]:
        """Return (quick_hash, sha256) if cached and file has not changed."""
        norm_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            entry = self._entries.get(norm_key)
            if not entry:
                return None
            if entry.get("size") == size and entry.get("mtime_ns") == mtime_ns:
                return entry.get("quick_hash", ""), entry.get("sha256", "")
        return None

    def put(self, path: str, size: int, mtime_ns: int, quick_hash: str = "", sha256: str = ""):
        """Store or update hash entry."""
        norm_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            existing = self._entries.get(norm_key, {})
            existing["size"] = size
            existing["mtime_ns"] = mtime_ns
            if quick_hash:
                existing["quick_hash"] = quick_hash
            if sha256:
                existing["sha256"] = sha256
            self._entries[norm_key] = existing
            self._dirty_count += 1
            if self._dirty_count >= 5000:
                self._save_unlocked()

    def save(self):
        with self._lock:
            self._save_unlocked()

    def _save_unlocked(self):
        if self._dirty_count == 0:
            return
        # Prune nonexistent paths periodically when cache grows large to bound disk & memory footprint
        now = time.monotonic()
        if len(self._entries) > 50000 and (now - getattr(self, "_last_prune_time", 0.0) >= 3600.0):
            self._last_prune_time = now
            self._entries = {k: v for k, v in self._entries.items() if os.path.exists(k)}
        tmp_path = None
        try:
            tmp = tempfile.NamedTemporaryFile("w", dir=str(self.cache_file.parent), delete=False, encoding="utf-8")
            tmp_path = tmp.name
            json.dump(self._entries, tmp, ensure_ascii=False)
            tmp.close()
            os.replace(tmp_path, str(self.cache_file))
            self._dirty_count = 0
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


class PhotoDHashCache:
    """Thread-safe persistent cache for photo perceptual dHash and dimensions."""

    def __init__(self, filename: str = "photo_dhash_cache.json"):
        self.cache_file = get_cache_dir() / filename
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._dirty_count = 0
        self._last_prune_time = time.monotonic()
        self._load()

    def _load(self):
        if not self.cache_file.exists():
            return
        try:
            with open(self.cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    self._entries = data
        except Exception:
            self._entries = {}

    def get(self, path: str, size: int, mtime_ns: int) -> Optional[Tuple[int, int, int]]:
        """Return (dhash_int, width, height) if cached and photo is unchanged."""
        norm_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            entry = self._entries.get(norm_key)
            if not entry:
                return None
            if entry.get("size") == size and entry.get("mtime_ns") == mtime_ns:
                dhash_val = entry.get("dhash")
                w = entry.get("width", 0)
                h = entry.get("height", 0)
                if dhash_val is not None:
                    return int(dhash_val), w, h
        return None

    def get_extra(self, path: str, size: int, mtime_ns: int) -> Optional[Tuple[int, bytes]]:
        """Return (vdhash_int, rgb4x4_bytes) if cached and photo is unchanged."""
        norm_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            entry = self._entries.get(norm_key)
            if not entry:
                return None
            if entry.get("size") == size and entry.get("mtime_ns") == mtime_ns:
                vd = entry.get("vdhash")
                rgb_hex = entry.get("rgb4x4")
                if vd is not None and rgb_hex:
                    return int(vd), bytes.fromhex(rgb_hex)
        return None

    def put(self, path: str, size: int, mtime_ns: int, dhash: int, width: int, height: int,
            vdhash: Optional[int] = None, rgb4x4: str = ""):
        norm_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            record: Dict[str, Any] = {
                "size": size,
                "mtime_ns": mtime_ns,
                "dhash": dhash,
                "width": width,
                "height": height,
            }
            if vdhash is not None:
                record["vdhash"] = vdhash
            if rgb4x4:
                record["rgb4x4"] = rgb4x4
            self._entries[norm_key] = record
            self._dirty_count += 1
            if self._dirty_count >= 2000:
                self._save_unlocked()

    def get_rotations(self, path: str, identity: tuple):
        """Return the four orientation signatures for an unchanged photo."""
        norm_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            entry = self._entries.get(norm_key)
            if not isinstance(entry, dict) or entry.get("identity") != list(identity):
                return None
            try:
                rotations = tuple((h, v, bytes.fromhex(rgb)) for h, v, rgb in entry["rotations"])
                if len(rotations) != 4 or any(
                    len(rgb) != 48 or type(h) is not int or type(v) is not int
                    or not (0 <= h < 2**64 and 0 <= v < 2**64) for h, v, rgb in rotations
                ):
                    return None
                return rotations, int(entry["width"]), int(entry["height"]), str(entry["format"])
            except (KeyError, TypeError, ValueError):
                return None

    def put_rotations(self, path: str, identity: tuple, rotations, width: int, height: int, fmt: str):
        norm_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            self._entries[norm_key] = {
                "identity": list(identity), "rotations": [(h, v, rgb.hex()) for h, v, rgb in rotations],
                "width": width, "height": height, "format": fmt,
            }
            self._dirty_count += 1
            if self._dirty_count >= 2000:
                self._save_unlocked()

    def save(self):
        with self._lock:
            self._save_unlocked()

    def _save_unlocked(self):
        if self._dirty_count == 0:
            return
        # Prune nonexistent paths periodically when cache grows large to bound disk & memory footprint
        now = time.monotonic()
        if len(self._entries) > 50000 and (now - getattr(self, "_last_prune_time", 0.0) >= 3600.0):
            self._last_prune_time = now
            self._entries = {k: v for k, v in self._entries.items() if os.path.exists(k)}
        tmp_path = None
        try:
            tmp = tempfile.NamedTemporaryFile("w", dir=str(self.cache_file.parent), delete=False, encoding="utf-8")
            tmp_path = tmp.name
            json.dump(self._entries, tmp, ensure_ascii=False)
            tmp.close()
            os.replace(tmp_path, str(self.cache_file))
            self._dirty_count = 0
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


_GLOBAL_HASH_CACHE: Optional[HashCache] = None
_GLOBAL_PHOTO_CACHE: Optional[PhotoDHashCache] = None
_GLOBAL_ROTATION_CACHE: PhotoDHashCache | None = None
_ROTATION_CACHE_LOCK = threading.Lock()


def get_global_hash_cache() -> HashCache:
    global _GLOBAL_HASH_CACHE
    if _GLOBAL_HASH_CACHE is None:
        _GLOBAL_HASH_CACHE = HashCache()
    return _GLOBAL_HASH_CACHE


def get_global_photo_cache() -> PhotoDHashCache:
    global _GLOBAL_PHOTO_CACHE
    if _GLOBAL_PHOTO_CACHE is None:
        _GLOBAL_PHOTO_CACHE = PhotoDHashCache()
    return _GLOBAL_PHOTO_CACHE


def get_global_rotation_cache() -> PhotoDHashCache:
    global _GLOBAL_ROTATION_CACHE
    with _ROTATION_CACHE_LOCK:
        if _GLOBAL_ROTATION_CACHE is None:
            _GLOBAL_ROTATION_CACHE = PhotoDHashCache("photo_dhash_rot4_v1_cache.json")
        return _GLOBAL_ROTATION_CACHE
