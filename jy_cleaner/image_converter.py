"""JY File Cleaner - Image Converter & Resizer.

Batch converts images between JPG, PNG, and WebP, and applies proportional resizing
while strictly protecting original files.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .core import SafetyError, check_user_protection

try:
    from PIL import Image, ImageOps
    PILLOW_AVAILABLE = True
except ImportError:
    PILLOW_AVAILABLE = False


@dataclass
class ImageConvertOptions:
    target_format: str = "WEBP"  # "JPEG", "PNG", "WEBP"
    resize_mode: str = "none"  # "none", "percent", "max_dimension", "exact", "width_aspect"
    scale_percent: int = 100
    max_dimension: int = 1920
    exact_width: int = 800
    exact_height: int = 600
    quality: int = 85
    output_dir: Optional[str] = None
    suffix: str = ""  # Suffix appended if output_dir is same as source


def get_image_metadata(file_path: str) -> Optional[dict]:
    """Read basic metadata (resolution, format, size) for a single image."""
    if not PILLOW_AVAILABLE or not os.path.isfile(file_path):
        return None
    try:
        with Image.open(file_path) as img:
            img = ImageOps.exif_transpose(img)
            w, h = img.size
            fmt = img.format or os.path.splitext(file_path)[1].lstrip(".").upper()
        sz = os.path.getsize(file_path)
        from .core import human_size
        return {
            "path": file_path,
            "filename": os.path.basename(file_path),
            "width": w,
            "height": h,
            "resolution": f"{w} x {h}",
            "format": fmt,
            "size": sz,
            "size_str": human_size(sz),
        }
    except Exception:
        return None


def convert_single_image(
    src_path: str,
    options: ImageConvertOptions,
) -> Tuple[bool, str, str]:
    """Convert and resize a single image.

    Returns:
        (success, dest_path, message)
    """
    if not PILLOW_AVAILABLE:
        return False, "", "Pillow 라이브러리가 필요합니다."

    try:
        with Image.open(src_path) as img:
            img = ImageOps.exif_transpose(img)
            orig_w, orig_h = img.size

            # Determine new dimensions
            def _round(v: float) -> int:
                return int(v + 0.5)

            new_w, new_h = orig_w, orig_h
            if options.resize_mode in ("percent", "percent_80", "percent_50", "percent_30"):
                pct = options.scale_percent
                if options.resize_mode == "percent_80":
                    pct = 80
                elif options.resize_mode == "percent_50":
                    pct = 50
                elif options.resize_mode == "percent_30":
                    pct = 30
                if pct > 0:
                    scale = pct / 100.0
                    new_w = max(1, _round(orig_w * scale))
                    new_h = max(1, _round(orig_h * scale))
            elif options.resize_mode == "max_dimension" and options.max_dimension > 0:
                max_side = max(orig_w, orig_h)
                if max_side > options.max_dimension:
                    scale = options.max_dimension / float(max_side)
                    new_w = max(1, _round(orig_w * scale))
                    new_h = max(1, _round(orig_h * scale))
            elif options.resize_mode == "width_aspect" and options.exact_width > 0:
                scale = options.exact_width / float(orig_w)
                new_w = options.exact_width
                new_h = max(1, _round(orig_h * scale))
            elif options.resize_mode == "height_aspect" and options.exact_height > 0:
                scale = options.exact_height / float(orig_h)
                new_h = options.exact_height
                new_w = max(1, _round(orig_w * scale))
            elif options.resize_mode == "exact":
                new_w = max(1, options.exact_width)
                new_h = max(1, options.exact_height)
            if (new_w, new_h) != (orig_w, orig_h):
                img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

            # Determine target extension and format
            fmt = options.target_format.upper()
            ext_map = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
            dest_ext = ext_map.get(fmt, f".{fmt.lower()}")

            src_stem = Path(src_path).stem
            dest_dir = options.output_dir or os.path.dirname(src_path)
            check_user_protection(os.path.abspath(dest_dir or "."))
            os.makedirs(dest_dir, exist_ok=True)

            out_filename = f"{src_stem}{options.suffix}{dest_ext}"
            dest_path = os.path.join(dest_dir, out_filename)

            # Avoid overwriting original file OR any existing file in destination
            counter = 1
            while (
                os.path.abspath(dest_path).lower() == os.path.abspath(src_path).lower()
                or os.path.exists(dest_path)
            ):
                out_filename = f"{src_stem}{options.suffix}_{counter}{dest_ext}"
                dest_path = os.path.join(dest_dir, out_filename)
                counter += 1

            # Handle color mode for JPEG (no alpha)
            save_img = img
            if fmt == "JPEG" and img.mode in ("RGBA", "LA", "P"):
                save_img = Image.new("RGB", img.size, (255, 255, 255))
                if img.mode == "RGBA":
                    save_img.paste(img, mask=img.split()[3])
                else:
                    save_img.paste(img.convert("RGB"))

            # Save with quality atomically via temp file + integrity verification
            save_kwargs = {}
            if fmt in ("JPEG", "WEBP"):
                save_kwargs["quality"] = options.quality
                if fmt == "WEBP":
                    save_kwargs["method"] = 6

            check_user_protection(dest_path)
            with tempfile.NamedTemporaryFile(suffix=".tmp_conv", dir=dest_dir, delete=False) as temporary:
                tmp_dest = temporary.name
            try:
                check_user_protection(tmp_dest)
                save_img.save(tmp_dest, fmt, **save_kwargs)
                if not os.path.exists(tmp_dest) or os.path.getsize(tmp_dest) == 0:
                    raise OSError("변환 결과 파일이 비어 있습니다")
                with Image.open(tmp_dest) as verify_img:
                    verify_img.verify()

                # Re-verify collision right before moving, ensuring no existing file is overwritten
                while os.path.exists(dest_path):
                    out_filename = f"{src_stem}{options.suffix}_{counter}{dest_ext}"
                    dest_path = os.path.join(dest_dir, out_filename)
                    counter += 1
                try:
                    check_user_protection(tmp_dest)
                    check_user_protection(dest_path)
                    os.rename(tmp_dest, dest_path)
                except FileExistsError:
                    while os.path.exists(dest_path):
                        out_filename = f"{src_stem}{options.suffix}_{counter}{dest_ext}"
                        dest_path = os.path.join(dest_dir, out_filename)
                        counter += 1
                    check_user_protection(tmp_dest)
                    check_user_protection(dest_path)
                    os.rename(tmp_dest, dest_path)
            except Exception:
                if os.path.exists(tmp_dest):
                    try:
                        check_user_protection(tmp_dest)
                        os.unlink(tmp_dest)
                    except (OSError, SafetyError):
                        pass
                raise

            return True, dest_path, f"변환 완료 ({orig_w}x{orig_h} -> {new_w}x{new_h})"
    except Exception as e:
        return False, "", f"변환 오류: {e}"


def batch_convert_images(
    src_paths: List[str],
    options: ImageConvertOptions,
    callback: Optional[Callable[[str, bool, str], None]] = None,
) -> Tuple[int, int, List[str]]:
    """Batch convert images."""
    success_count = 0
    fail_count = 0
    errors: List[str] = []

    for path in src_paths:
        ok, out_path, msg = convert_single_image(path, options)
        if ok:
            success_count += 1
            if callback:
                callback(path, True, f"{out_path} ({msg})")
        else:
            fail_count += 1
            errors.append(f"{path}: {msg}")
            if callback:
                callback(path, False, msg)

    return success_count, fail_count, errors
