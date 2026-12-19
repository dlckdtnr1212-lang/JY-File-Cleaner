"""JY File Cleaner - Photo EXIF Metadata Viewer.

Extracts camera model, capture time, exposure, ISO, resolution, and GPS presence.
"""

from __future__ import annotations

import os
import re
import struct
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO, Dict, Optional

from .core import windows_convert_time

try:
    from PIL import ExifTags, Image
    PILLOW_AVAILABLE = True
except ImportError:
    PILLOW_AVAILABLE = False


PHOTO_DATE_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".tif", ".tiff", ".avif", ".heic", ".heif",
})
EXIF_ORIGINAL_FORMAT = "%Y:%m:%d %H:%M:%S"
EXIF_TIMESTAMP = re.compile(r"[0-9]{4}:[0-9]{2}:[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")
EXIF_OFFSET = re.compile(r"[+-][0-9]{2}:[0-5][0-9]")


@dataclass(frozen=True)
class PhotoSortDate:
    value: date | None
    basis: str

    def as_dict(self) -> dict[str, str | None]:
        return {"photo_date": self.value.isoformat() if self.value is not None else None, "date_basis": self.basis}


def _original_capture_date(stream: BinaryIO, now: datetime) -> date | None:
    if not PILLOW_AVAILABLE:
        return None
    try:
        with Image.open(stream) as image:
            exif = image.getexif()
            original = exif.get_ifd(ExifTags.IFD.Exif)
            date_tag = ExifTags.Base.DateTimeOriginal
            offset_tag = ExifTags.Base.OffsetTimeOriginal
            recorded = original.get(date_tag, exif.get(date_tag))
            offset = original.get(offset_tag, exif.get(offset_tag))
        if not isinstance(recorded, str) or not EXIF_TIMESTAMP.fullmatch(recorded):
            return None
        if offset is None or offset in ("", "   :  "):
            captured = datetime.strptime(recorded, EXIF_ORIGINAL_FORMAT)
            reference = now.replace(tzinfo=None)
        elif isinstance(offset, str) and EXIF_OFFSET.fullmatch(offset):
            captured = datetime.strptime(f"{recorded} {offset}", f"{EXIF_ORIGINAL_FORMAT} %z")
            reference = now
        else:
            return None
        return captured.date() if captured <= reference else None
    except (OSError, ValueError, TypeError, SyntaxError, EOFError, IndexError, KeyError, struct.error,
            OverflowError, ZeroDivisionError, Image.DecompressionBombError):
        return None


def read_photo_sort_date(stream: BinaryIO, now: datetime, *, mtime: float | None = None) -> PhotoSortDate:
    """Use the camera calendar date, with an optional local file modification date."""
    captured = _original_capture_date(stream, now)
    if captured is not None:
        return PhotoSortDate(captured, "EXIF")
    if mtime is not None:
        try:
            modified = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=mtime)
            if modified <= now:
                local = (windows_convert_time(modified, to_utc=False) if sys.platform == "win32"
                         else modified.astimezone())
                return PhotoSortDate(local.date(), "MTIME")
        except (OSError, OverflowError, ValueError):
            return PhotoSortDate(None, "UNKNOWN")
    return PhotoSortDate(None, "UNKNOWN")


@dataclass
class PhotoMetadata:
    filepath: str
    filename: str
    file_size: int
    resolution: str
    format: str
    camera_make: str = "정보 없음"
    camera_model: str = "정보 없음"
    date_taken: str = "정보 없음"
    exposure_time: str = "정보 없음"
    f_number: str = "정보 없음"
    iso: str = "정보 없음"
    focal_length: str = "정보 없음"
    has_gps: bool = False
    raw_tags: Dict[str, Any] = field(default_factory=dict)


def read_photo_exif(filepath: str) -> Optional[PhotoMetadata]:
    """Read EXIF and basic properties of an image file."""
    if not PILLOW_AVAILABLE or not os.path.isfile(filepath):
        return None

    try:
        stat = os.stat(filepath)
        with Image.open(filepath) as img:
            w, h = img.size
            fmt = img.format or "알 수 없음"

            meta = PhotoMetadata(
                filepath=filepath,
                filename=os.path.basename(filepath),
                file_size=stat.st_size,
                resolution=f"{w} x {h}",
                format=fmt,
            )

            # Extract EXIF if available
            exif_data = img._getexif()
            if not exif_data:
                return meta

            tag_map = {ExifTags.TAGS.get(k, k): v for k, v in exif_data.items()}
            meta.raw_tags = {str(k): str(v) for k, v in tag_map.items()}

            meta.camera_make = str(tag_map.get("Make", "정보 없음")).strip()
            meta.camera_model = str(tag_map.get("Model", "정보 없음")).strip()
            meta.date_taken = str(tag_map.get("DateTimeOriginal", tag_map.get("DateTime", "정보 없음"))).strip()

            exp = tag_map.get("ExposureTime")
            if exp:
                meta.exposure_time = f"{exp}s"

            fnum = tag_map.get("FNumber")
            if fnum:
                meta.f_number = f"f/{fnum}"

            iso_val = tag_map.get("ISOSpeedRatings") or tag_map.get("ISO")
            if iso_val:
                meta.iso = f"ISO {iso_val}"

            focal = tag_map.get("FocalLength")
            if focal:
                meta.focal_length = f"{focal}mm"

            meta.has_gps = "GPSInfo" in tag_map

            return meta
    except Exception:
        return None
