"""JY File Cleaner - Image Converter & Resizer.

Batch converts images between JPG, PNG, and WebP, and applies proportional resizing
while strictly protecting original files.
"""

from __future__ import annotations

import errno
import hashlib
import io
import os
import re
import tempfile
import unicodedata
from base64 import b64encode
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import pdf_tools as _file_safety
from .core import SafetyError, check_user_protection, fingerprint
from .pdf_tools import PdfMergeError

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps, features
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


MAX_STITCH_PHOTOS = 32
_STITCH_INPUT_BYTES = 128 * 1024 * 1024
_STITCH_SIDE = 16_000
_STITCH_PHOTO_PIXELS = 20_000_000
_STITCH_TOTAL_PIXELS = 24_000_000
_STITCH_CANVAS_PIXELS = 24_000_000
_STITCH_MAX_PADDING = 256
_STITCH_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}
_STITCH_COLORS = {"transparent": (0, 0, 0, 0), "white": "white", "black": "black"}
_TARGET_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
_TARGET_INPUT_FORMATS = _STITCH_FORMATS | _TARGET_FORMATS
_TARGET_MAX_BYTES = 32_000_000
_TARGET_QUALITIES = (92, 80, 65, 50, 35)
_TARGET_MIN_LONG_SIDE = 640
_TARGET_SCALES = (85, 65, 45)
MAX_TARGET_ATTEMPTS = len(_TARGET_QUALITIES) * (len(_TARGET_SCALES) + 2)
MAX_PRIVACY_PHOTOS = 32
MAX_ROTATE_PHOTOS = MAX_STITCH_PHOTOS
_CROP_ANCHORS = ("center", "top", "bottom", "left", "right")
_WATERMARK_ANCHORS = ("center", "top-left", "top-right", "bottom-left", "bottom-right")
_WATERMARK_FONTS = ("malgun.ttf", "segoeui.ttf", "arial.ttf", "gulim.ttc")
_WATERMARK_KOREAN_FACES = {"malgun gothic": "맑은 고딕", "gulim": "굴림"}
_WATERMARK_LAYER_PIXELS = 4_000_000
_WATERMARK_LOGO_BYTES = 16 * 1024 * 1024
_PRIVACY_TOTAL_PIXELS = 80_000_000
_PRIVACY_IMAGE_BYTES = 48 * 1024 * 1024
_PRIVACY_BATCH_BYTES = 128 * 1024 * 1024
_PRIVACY_ICC_BYTES = 4 * 1024 * 1024
_ICC_MARKER = b"ICC_PROFILE\0"


@dataclass(frozen=True)
class StitchPhoto:
    path: Path
    signature: tuple
    size: tuple[int, int]
    position: tuple[int, int]


@dataclass(frozen=True)
class StitchPlan:
    photos: tuple[StitchPhoto, ...]
    destination: Path
    parent: tuple
    size: tuple[int, int]
    format: str
    background: str

    def review(self):
        return {"width": self.size[0], "height": self.size[1], "name": self.destination.name}

    @property
    def output_limit(self):
        # Allow lossless RGBA output, row filters and container overhead.
        return self.size[0] * self.size[1] * 4 + 1024 * 1024


@contextmanager
def _open_still_photo(path, expected, remaining_pixels, checkpoint, *, operation="stitch"):
    formats = {"target": _TARGET_INPUT_FORMATS, "rotate": _TARGET_INPUT_FORMATS, "crop": _TARGET_INPUT_FORMATS,
               "watermark": _TARGET_INPUT_FORMATS,
               "privacy": _TARGET_FORMATS}.get(operation, _STITCH_FORMATS)
    allowed = sorted(set(formats.values()))
    if fingerprint(_file_safety._path_info(path)) != expected:
        raise PdfMergeError("changed", path)
    try:
        with path.open("rb") as source:
            opened = fingerprint(os.fstat(source.fileno()))
            if opened[:5] != expected[:5]:
                raise PdfMergeError("changed", path)
            with Image.open(source, formats=allowed) as probe:
                if getattr(probe, "n_frames", 1) != 1:
                    raise PdfMergeError(f"{operation}_frames", path)
                if probe.format != formats[path.suffix.lower()]:
                    raise PdfMergeError(f"{operation}_format", path)
                width, height = probe.size
                pixels = width * height
                if (max(width, height) > _STITCH_SIDE
                        or pixels > min(_STITCH_PHOTO_PIXELS, remaining_pixels)
                        or (Image.MAX_IMAGE_PIXELS is not None and pixels > Image.MAX_IMAGE_PIXELS)):
                    raise PdfMergeError(f"{operation}_limit", path)
                if probe.format == "PNG":
                    probe.verify()
                    if operation == "watermark":
                        # IHDR stores bit depth at byte 24. Pillow opens some 16-bit color PNGs as RGB.
                        source.seek(24)
                        if source.read(1) == b"\x10":
                            raise PdfMergeError("watermark_depth", path)
            checkpoint()
            source.seek(0)
            with Image.open(source, formats=allowed) as image:
                ImageOps.exif_transpose(image, in_place=True)
                checkpoint()
                yield image
            if fingerprint(os.fstat(source.fileno())) != opened:
                raise PdfMergeError("changed", path)
    except Image.DecompressionBombError as exc:
        raise PdfMergeError(f"{operation}_limit", path) from exc
    except (OSError, SyntaxError, ValueError, TypeError, OverflowError) as exc:
        raise PdfMergeError(f"{operation}_invalid", path) from exc


def plan_photo_stitch(values, output, options, cancel, progress):
    if not PILLOW_AVAILABLE:
        raise PdfMergeError("stitch_dependency")
    if not isinstance(values, (list, tuple)) or not 2 <= len(values) <= MAX_STITCH_PHOTOS:
        raise PdfMergeError("stitch_count")
    if not isinstance(options, dict):
        raise PdfMergeError("stitch_options")
    direction, align, padding, fmt, background = (
        options.get(key) for key in ("direction", "align", "padding", "format", "background")
    )
    if (direction not in ("horizontal", "vertical") or align not in ("start", "center", "end")
            or type(padding) is not int or not 0 <= padding <= _STITCH_MAX_PADDING
            or fmt not in ("JPEG", "PNG") or background not in ("transparent", "white", "black")):
        raise PdfMergeError("stitch_options")

    destination = _file_safety._absolute_path(output)
    if _STITCH_FORMATS.get(destination.suffix.lower()) != fmt:
        raise PdfMergeError("stitch_output", destination)

    def checkpoint():
        _file_safety._check_cancel(cancel)

    sources = {}
    source_ids = set()
    for value in values:
        checkpoint()
        path = _file_safety._absolute_path(value)
        if path.suffix.lower() not in _STITCH_FORMATS:
            raise PdfMergeError("stitch_format", path)
        signature = fingerprint(_file_safety._path_info(path))
        if path in sources or signature[:2] in source_ids:
            raise PdfMergeError("same", path)
        source_ids.add(signature[:2])
        sources[path] = signature
    if sum(signature[3] for signature in sources.values()) > _STITCH_INPUT_BYTES:
        raise PdfMergeError("stitch_limit")
    parent = _file_safety._destination(destination, source_ids, None, 0)

    horizontal = direction == "horizontal"
    remaining = _STITCH_TOTAL_PIXELS
    sizes = []
    for index, (path, signature) in enumerate(sources.items()):
        checkpoint()
        progress("stitch_read", index, path.name)
        with _open_still_photo(path, signature, remaining, checkpoint) as image:
            width, height = image.size
            sizes.append((width, height))
            remaining -= width * height

    along, across = zip(*(size if horizontal else size[::-1] for size in sizes), strict=True)
    length = sum(along) + padding * (len(sizes) + 1)
    breadth = max(across) + 2 * padding
    if (max(length, breadth) > _STITCH_SIDE or length * breadth > _STITCH_CANVAS_PIXELS
            or (Image.MAX_IMAGE_PIXELS is not None and length * breadth > Image.MAX_IMAGE_PIXELS)):
        raise PdfMergeError("stitch_limit")

    photos = []
    offset = padding
    divisor = {"start": None, "center": 2, "end": 1}[align]
    for ((path, signature), size, extent, span) in zip(sources.items(), sizes, along, across, strict=True):
        gap = max(across) - span
        cross = padding + (gap // divisor if divisor else 0)
        position = (offset, cross) if horizontal else (cross, offset)
        photos.append(StitchPhoto(path, signature, size, position))
        offset += extent + padding
    size = (length, breadth) if horizontal else (breadth, length)
    plan = StitchPlan(tuple(photos), destination, parent, size, fmt, "white" if fmt == "JPEG" else background)
    _file_safety._destination(destination, source_ids, parent, plan.output_limit + _file_safety._DISK_RESERVE)
    checkpoint()
    return plan


def _stitch_pixel_digest(image, checkpoint):
    digest = hashlib.sha256()
    for top in range(0, image.height, 32):
        checkpoint()
        with image.crop((0, top, image.width, min(top + 32, image.height))) as strip:
            digest.update(strip.tobytes())
    return digest.digest()


def _publish_encoded_image(encoded, destination, parent, sources, operation, checkpoint, verifying, verify,
                           *, on_stage_left=None):
    source_ids = {signature[:2] for signature in sources.values()}
    stage = stage_id = None
    try:
        checkpoint()
        expected_bytes = len(encoded)
        _file_safety._destination(destination, source_ids, parent, expected_bytes + _file_safety._DISK_RESERVE)
        fd, name = tempfile.mkstemp(prefix=f".jy-{operation}-", suffix=".tmp", dir=destination.parent)
        with os.fdopen(fd, "wb") as staged:
            stage = Path(name)
            stage_id = fingerprint(os.fstat(staged.fileno()))[:2]
            if fingerprint(_file_safety._path_info(stage))[:2] != stage_id:
                raise PdfMergeError("changed", destination)
            expected_digest = hashlib.sha256(encoded).digest()
            staged.write(encoded)
            staged.flush()
            os.fsync(staged.fileno())
        checkpoint()
        verifying()
        checkpoint()
        signature = fingerprint(_file_safety._path_info(stage))
        with stage.open("rb") as saved:
            if fingerprint(os.fstat(saved.fileno()))[:5] != signature[:5] or signature[:2] != stage_id:
                raise PdfMergeError("changed", destination)
            if signature[3] != expected_bytes or hashlib.file_digest(saved, "sha256").digest() != expected_digest:
                raise PdfMergeError(f"{operation}_verify", destination)
            saved.seek(0)
            verify(saved)
        for path, expected in sources.items():
            checkpoint()
            if fingerprint(_file_safety._path_info(path)) != expected:
                raise PdfMergeError("changed", path)
        _file_safety._destination(destination, source_ids, parent, _file_safety._DISK_RESERVE)
        if fingerprint(_file_safety._path_info(stage)) != signature:
            raise PdfMergeError("changed", destination)
        checkpoint()
        if os.name != "nt":
            raise PdfMergeError("io", destination)
        stage.rename(destination)
        stage = None
        return signature[3]
    except FileExistsError as exc:
        raise PdfMergeError("exists", destination) from exc
    except OSError as exc:
        raise PdfMergeError("space" if exc.errno == errno.ENOSPC else "io", destination) from exc
    finally:
        if stage is not None:
            state = _file_safety._clean_stage(stage, stage_id, parent)
            if state != "none" and on_stage_left is not None:
                on_stage_left({"state": state, "path": str(stage)})


def stitch_photos(plan, cancel, progress):
    def checkpoint():
        _file_safety._check_cancel(cancel)

    destination = plan.destination
    sources = {photo.path: photo.signature for photo in plan.photos}
    checkpoint()
    _file_safety._destination(destination, {signature[:2] for signature in sources.values()}, plan.parent,
                              plan.output_limit + _file_safety._DISK_RESERVE)
    for path, expected in sources.items():
        checkpoint()
        if fingerprint(_file_safety._path_info(path)) != expected:
            raise PdfMergeError("changed", path)

    mode = "RGB" if plan.format == "JPEG" else "RGBA"
    encoded = io.BytesIO()
    try:
        with _file_safety._BoundedPdf(encoded, plan.output_limit) as buffer:
            with Image.new(mode, plan.size, _STITCH_COLORS[plan.background]) as canvas:
                for index, photo in enumerate(plan.photos):
                    progress("stitch_read", index, photo.path.name)
                    checkpoint()
                    with _open_still_photo(photo.path, photo.signature, _STITCH_PHOTO_PIXELS, checkpoint) as image:
                        if image.size != photo.size:
                            raise PdfMergeError("changed", photo.path)
                        with image.convert("RGBA") as rgba:
                            if mode == "RGBA":
                                canvas.alpha_composite(rgba, photo.position)
                            else:
                                with rgba.getchannel("A") as alpha:
                                    canvas.paste(rgba, photo.position, alpha)
                checkpoint()
                progress("stitch_write", len(plan.photos), destination.name)
                settings = {"quality": 90} if plan.format == "JPEG" else {}
                pixels = _stitch_pixel_digest(canvas, checkpoint) if plan.format == "PNG" else None
                canvas.save(buffer, plan.format, **settings)
                buffer.flush()

            def verify(saved):
                with Image.open(saved, formats=[plan.format]) as result:
                    if result.format != plan.format or result.mode != mode or result.size != plan.size:
                        raise PdfMergeError("stitch_verify", destination)
                    result.load()
                    if pixels is not None and _stitch_pixel_digest(result, checkpoint) != pixels:
                        raise PdfMergeError("stitch_verify", destination)

            with encoded.getbuffer() as payload:
                _publish_encoded_image(payload, destination, plan.parent, sources, "stitch", checkpoint,
                                       lambda: progress("stitch_verify", len(plan.photos), destination.name), verify)
    except PdfMergeError as exc:
        if exc.code == "limit":
            raise PdfMergeError("stitch_limit", destination) from exc
        raise
    except OSError as exc:
        raise PdfMergeError("space" if exc.errno == errno.ENOSPC else "io", destination) from exc
    return {"width": plan.size[0], "height": plan.size[1], "path": str(destination)}


def _target_bytes(value, unit):
    if (unit not in ("KB", "MB") or not isinstance(value, str)
            or len(value) > 12 or not re.fullmatch(r"(?:[0-9]{1,8}|[0-9]{0,8}\.[0-9]{1,3})", value)):
        raise PdfMergeError("target_value")
    whole, _, fraction = value.partition(".")
    count = (int(whole or "0") * 1000 + int(fraction.ljust(3, "0"))) * (1000 if unit == "MB" else 1)
    if not 1 <= count <= _TARGET_MAX_BYTES:
        raise PdfMergeError("target_value")
    return count


def _target_image(image, fmt):
    if not image.has_transparency_data:
        return image.convert("RGB")
    if fmt == "WEBP":
        return image.convert("RGBA")
    with image.convert("RGBA") as rgba, rgba.getchannel("A") as alpha:
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=alpha)
    return background


def _find_target_encoding(image, fmt, limit, allow_resize, checkpoint, progress):
    longest = max(image.size)
    lengths = [longest]
    if allow_resize and longest > _TARGET_MIN_LONG_SIDE:
        lengths.extend(max(_TARGET_MIN_LONG_SIDE, longest * scale // 100) for scale in _TARGET_SCALES)
        lengths.append(_TARGET_MIN_LONG_SIDE)
    settings = {"method": 3, "alpha_quality": 100} if fmt == "WEBP" else {}
    attempts = 0
    for length in dict.fromkeys(lengths):
        checkpoint()
        size = tuple(max(1, (dimension * length + longest // 2) // longest) for dimension in image.size)
        candidate = nullcontext(image) if size == image.size else image.resize(size, Image.Resampling.LANCZOS)
        with candidate as current:
            for quality in _TARGET_QUALITIES:
                checkpoint()
                progress(attempts)
                attempts += 1
                encoded = io.BytesIO()
                try:
                    with _file_safety._BoundedPdf(encoded, limit) as buffer:
                        current.save(buffer, fmt, quality=quality, **settings)
                        buffer.flush()
                        checkpoint()
                        alpha = None
                        if current.mode == "RGBA":
                            with current.getchannel("A") as channel:
                                if channel.getextrema()[0] < 255:
                                    alpha = _stitch_pixel_digest(channel, checkpoint)
                        return encoded.getvalue(), size, quality, attempts, alpha
                except PdfMergeError as exc:
                    if exc.code != "limit":
                        raise
    raise PdfMergeError("target_unmet" if allow_resize else "target_unmet_fixed")


def fit_image_to_target(source, output, options, cancel, progress):
    """Save the first candidate that fits the byte budget in resolution/quality order."""
    if not PILLOW_AVAILABLE:
        raise PdfMergeError("target_dependency")
    if not isinstance(options, dict):
        raise PdfMergeError("target_value")
    limit = _target_bytes(options.get("target"), options.get("unit"))
    fmt = options.get("format")
    allow_resize = options.get("allow_resize")
    if fmt not in ("JPEG", "WEBP") or type(allow_resize) is not bool:
        raise PdfMergeError("target_options")
    if fmt == "WEBP" and not features.check("webp"):
        raise PdfMergeError("target_dependency")

    path = _file_safety._absolute_path(source)
    destination = _file_safety._absolute_path(output)
    if path.suffix.lower() not in _TARGET_INPUT_FORMATS:
        raise PdfMergeError("target_format", path)
    if _TARGET_FORMATS.get(destination.suffix.lower()) != fmt:
        raise PdfMergeError("target_output", destination)

    def checkpoint():
        _file_safety._check_cancel(cancel)

    checkpoint()
    progress("target_read", 0, path.name)
    signature = fingerprint(_file_safety._path_info(path))
    if signature[3] > _STITCH_INPUT_BYTES:
        raise PdfMergeError("target_limit", path)
    parent = _file_safety._destination(destination, {signature[:2]}, None, limit + _file_safety._DISK_RESERVE)
    with _open_still_photo(path, signature, _STITCH_PHOTO_PIXELS, checkpoint, operation="target") as photo:
        image = _target_image(photo, fmt)
    try:
        with image:
            encoded, size, quality, attempts, alpha = _find_target_encoding(
                image, fmt, limit, allow_resize, checkpoint,
                lambda completed: progress("target_encode", completed, path.name),
            )
    except (OSError, ValueError) as exc:
        raise PdfMergeError("target_encode", path) from exc

    def verify(saved):
        try:
            with Image.open(saved, formats=[fmt]) as result:
                if result.format != fmt or result.size != size:
                    raise PdfMergeError("target_verify", destination)
                result.load()
                if alpha is not None:
                    if result.mode != "RGBA":
                        raise PdfMergeError("target_verify", destination)
                    with result.getchannel("A") as channel:
                        if _stitch_pixel_digest(channel, checkpoint) != alpha:
                            raise PdfMergeError("target_verify", destination)
        except (OSError, ValueError) as exc:
            raise PdfMergeError("target_verify", destination) from exc

    if not 1 <= len(encoded) <= limit:
        raise PdfMergeError("target_verify", destination)
    progress("target_write", attempts, destination.name)
    actual = _publish_encoded_image(encoded, destination, parent, {path: signature}, "target", checkpoint,
                                    lambda: progress("target_verify", attempts, destination.name), verify)
    return {"path": str(destination), "width": size[0], "height": size[1],
            "target": limit, "bytes": actual, "quality": quality, "attempts": attempts}


def _jpeg_icc(parts):
    if not parts:
        return None
    ordered = sorted(parts, key=lambda part: part[12:13])
    count = len(ordered)
    if any(len(part) < 15 or part[12:14] != bytes((index, count))
           for index, part in enumerate(ordered, 1)):
        raise ValueError("Incomplete JPEG ICC profile")
    return b"".join(part[14:] for part in ordered)


def _clean_jpeg_icc(data):
    """Inspect the complete baseline JPEG structure emitted by our encoder."""
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("Missing JPEG SOI")
    offset = 2
    icc = []
    while offset + 4 <= len(data):
        if data[offset] != 0xFF:
            break
        marker = data[offset + 1]
        length = int.from_bytes(data[offset + 2:offset + 4], "big")
        end = offset + 2 + length
        if length < 2 or end > len(data):
            break
        if marker == 0xDA:
            # Byte-stuffed FF00 and restart markers belong to the entropy-coded scan.
            tail = re.compile(rb"\xff([^\xff\x00\xd0-\xd7])").search(data, end)
            if tail and tail[1] == b"\xd9" and tail.end() == len(data):
                return _jpeg_icc(icc)
            break
        if marker not in (0xC0, 0xC4, 0xDB, 0xDD):
            payload = data[offset + 4:end]
            jfif = marker == 0xE0 and len(payload) == 14 and payload.startswith(b"JFIF\0") and payload[-2:] == b"\0\0"
            adobe = marker == 0xEE and len(payload) == 12 and payload.startswith(b"Adobe")
            if marker == 0xE2 and payload.startswith(_ICC_MARKER):
                icc.append(payload)
            elif not (jfif or adobe):
                raise ValueError("Unexpected JPEG segment")
        offset = end
    raise ValueError("Unverified JPEG structure")


def _clean_webp_icc(data):
    """Check RIFF boundaries and allow only still-picture and optional ICC chunks."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise ValueError("Invalid WebP container")
    chunks = []
    icc = None
    flags = 0
    offset = 12
    while offset < len(data):
        tag = data[offset:offset + 4]
        size = int.from_bytes(data[offset + 4:offset + 8], "little")
        end = offset + 8 + size
        padded = end + size % 2
        if not size or padded > len(data) or data[end:padded] not in (b"", b"\0"):
            raise ValueError("Invalid WebP chunk boundary")
        if tag == b"VP8X" and not chunks and size == 10:
            flags = data[offset + 8]
        elif tag == b"ICCP" and chunks == [b"VP8X"]:
            icc = data[offset + 8:end]
        elif tag not in (b"ALPH", b"VP8 ") or tag in chunks:
            raise ValueError("Unexpected WebP chunk")
        chunks.append(tag)
        offset = padded
    if (not chunks or chunks[-1] != b"VP8 " or flags & ~0x30
            or bool(flags & 0x20) != (icc is not None) or bool(flags & 0x10) != (b"ALPH" in chunks)):
        raise ValueError("Unverified WebP structure")
    return icc


def _selected_privacy_icc(image, fmt, keep_icc, path, *, operation="privacy"):
    if not keep_icc:
        return None
    profile = image.info.get("icc_profile")
    try:
        if fmt == "JPEG":
            parts = [data for marker, data in image.applist if marker == "APP2" and data.startswith(_ICC_MARKER)]
            if _jpeg_icc(parts) != profile:
                raise ValueError("Unverified source ICC")
        if profile is not None and (not isinstance(profile, bytes) or not 0 < len(profile) <= _PRIVACY_ICC_BYTES):
            raise ValueError("Unsupported ICC size")
    except ValueError as exc:
        raise PdfMergeError(f"{operation}_icc", path) from exc
    if operation == "watermark" and profile is not None and profile[16:20] != b"RGB ":
        raise PdfMergeError("watermark_profile", path)
    return profile


def _write_privacy_copy(source, signature, destination, parent, fmt, keep_icc, remaining_pixels,
                        limit, checkpoint, verifying, on_stage_left):
    with _open_still_photo(source, signature, remaining_pixels, checkpoint, operation="privacy") as image:
        profile = _selected_privacy_icc(image, fmt, keep_icc, source)
        size = image.size
        mode = image.mode if fmt == "JPEG" else ("RGBA" if image.has_transparency_data else "RGB")
        fresh = Image.new(mode, size)
        fresh.paste(image)
    alpha = None
    encoded = io.BytesIO()
    try:
        with fresh, _file_safety._BoundedPdf(encoded, limit) as stream:
            if mode == "RGBA":
                with fresh.getchannel("A") as channel:
                    if channel.getextrema()[0] < 255:
                        alpha = _stitch_pixel_digest(channel, checkpoint)
            checkpoint()
            settings = {"icc_profile": profile} if profile is not None else {}
            if fmt == "WEBP":
                settings.update(alpha_quality=100, method=3)
            fresh.save(stream, fmt, quality=90, **settings)
            stream.flush()
            data = encoded.getvalue()
    except PdfMergeError as exc:
        if exc.code == "limit":
            raise PdfMergeError("privacy_limit", destination) from exc
        raise

    def verify(saved):
        try:
            with Image.open(saved, formats=[fmt]) as result:
                if (result.format != fmt or result.size != size or result.getexif()
                        or {"exif", "xmp", "photoshop", "iptc"}.intersection(result.info)):
                    raise ValueError("Unexpected output metadata or image")
                result.load()
                if result.info.get("icc_profile") != profile:
                    raise PdfMergeError("privacy_icc", destination)
                if alpha is not None:
                    if result.mode != "RGBA":
                        raise ValueError("Missing output transparency")
                    with result.getchannel("A") as channel:
                        if _stitch_pixel_digest(channel, checkpoint) != alpha:
                            raise ValueError("Changed output transparency")
            saved.seek(0)
            inspect_container = _clean_jpeg_icc if fmt == "JPEG" else _clean_webp_icc
            if inspect_container(saved.read()) != profile:
                raise PdfMergeError("privacy_icc", destination)
        except (OSError, ValueError, SyntaxError, OverflowError) as exc:
            raise PdfMergeError("privacy_verify", destination) from exc

    actual = _publish_encoded_image(data, destination, parent, {source: signature}, "privacy", checkpoint,
                                    verifying, verify, on_stage_left=on_stage_left)
    return actual, size[0] * size[1], profile is not None


def remove_photo_metadata(values, output_folder, keep_icc, cancel, progress):
    """Re-encode supported photos individually and retain any already verified copies."""
    if (not isinstance(values, (tuple, list)) or not 1 <= len(values) <= MAX_PRIVACY_PHOTOS
            or any(not isinstance(value, str) for value in values)):
        raise PdfMergeError("privacy_count")
    pending = [Path(value).name for value in values]
    completed = kept = 0
    temporary = {"state": "none", "path": ""}

    def checkpoint():
        _file_safety._check_cancel(cancel)

    try:
        if not PILLOW_AVAILABLE:
            raise PdfMergeError("privacy_dependency")
        if type(keep_icc) is not bool:
            raise PdfMergeError("privacy_icc")
        folder = _file_safety._absolute_path(output_folder)
        parent = fingerprint(_file_safety._path_info(folder, directory=True))[:2]
        sources, outputs, source_ids = {}, {}, set()
        for value in values:
            checkpoint()
            path = _file_safety._absolute_path(value)
            fmt = _TARGET_FORMATS.get(path.suffix.lower())
            if fmt is None:
                raise PdfMergeError("privacy_format", path)
            if fmt == "WEBP" and not features.check("webp"):
                raise PdfMergeError("privacy_dependency", path)
            signature = fingerprint(_file_safety._path_info(path))
            if path in sources or signature[:2] in source_ids:
                raise PdfMergeError("same", path)
            source_ids.add(signature[:2])
            sources[path] = signature
            destination = _file_safety._absolute_path(str(folder / f"{path.stem}_cleaned{path.suffix}"))
            if destination in outputs:
                raise PdfMergeError("privacy_name", destination)
            outputs[destination] = fmt
        if sum(signature[3] for signature in sources.values()) > _STITCH_INPUT_BYTES:
            raise PdfMergeError("privacy_limit")

        remaining_pixels = _PRIVACY_TOTAL_PIXELS
        remaining_bytes = _PRIVACY_BATCH_BYTES
        for (source, signature), (destination, fmt) in zip(sources.items(), outputs.items(), strict=True):
            checkpoint()
            limit = min(_PRIVACY_IMAGE_BYTES, remaining_bytes)
            if not limit or not remaining_pixels:
                raise PdfMergeError("privacy_limit", source)
            _file_safety._destination(destination, source_ids, parent, limit + _file_safety._DISK_RESERVE)
            progress("privacy_encoding", completed, source.name)
            actual, pixels, retained = _write_privacy_copy(
                source, signature, destination, parent, fmt, keep_icc, remaining_pixels, limit,
                checkpoint, lambda count=completed, name=destination.name: progress("privacy_verify", count, name),
                temporary.update,
            )
            completed += 1
            kept += int(retained)
            remaining_bytes -= actual
            remaining_pixels -= pixels
        result = {"status": "done"}
    except PdfMergeError as exc:
        result = {"status": "cancelled" if exc.code == "cancelled" else "failed", "error": exc.code, "file": exc.file}
    except MemoryError:
        result = {"status": "failed", "error": "privacy_limit"}
    except Exception:  # noqa: BLE001 - Keep the completed count and pending list on failures.
        result = {"status": "failed", "error": "io"}
    return result | {"completed": completed, "pending": pending[completed:], "temporary": temporary, "icc_kept": kept}


@dataclass(frozen=True)
class RotationPhoto:
    source: Path
    signature: tuple
    destination: Path
    format: str
    oriented: tuple[int, int]
    size: tuple[int, int]


@dataclass(frozen=True)
class PhotoRotationPlan:
    folder: Path
    parent: tuple
    angle: int
    keep_icc: bool
    photos: tuple[RotationPhoto, ...]

    def review(self):
        return {"angle": self.angle, "photos": [
            {"source": photo.source.name, "name": photo.destination.name,
             "before_width": photo.oriented[0], "before_height": photo.oriented[1],
             "width": photo.size[0], "height": photo.size[1]}
            for photo in self.photos
        ]}


@dataclass(frozen=True)
class CropPhoto(RotationPhoto):
    box: tuple[int, int, int, int]
    thumbnail: str


@dataclass(frozen=True)
class PhotoCropPlan:
    folder: Path
    parent: tuple
    keep_icc: bool
    photos: tuple[CropPhoto, ...]

    def review(self):
        return {"photos": [
            {"source": photo.source.name, "name": photo.destination.name,
             "before_width": photo.oriented[0], "before_height": photo.oriented[1],
             "width": photo.size[0], "height": photo.size[1],
             "box": list(photo.box), "thumbnail": photo.thumbnail}
            for photo in self.photos
        ]}


@dataclass(frozen=True)
class WatermarkOptions:
    anchor: str
    scale: int
    opacity: int
    margin: int
    color: str
    text: str
    font: Path | None
    logo: Path | None
    logo_signature: tuple | None


@dataclass(frozen=True)
class WatermarkPhoto(RotationPhoto):
    box: tuple[int, int, int, int]
    layer_digest: bytes
    thumbnail: str


@dataclass(frozen=True)
class PhotoWatermarkPlan:
    folder: Path
    parent: tuple
    keep_icc: bool
    options: WatermarkOptions
    photos: tuple[WatermarkPhoto, ...]

    def review(self):
        return {
            "font": self.options.font.name if self.options.font else "",
            "photos": [
                {"source": photo.source.name, "name": photo.destination.name,
                 "width": photo.size[0], "height": photo.size[1],
                 "box": list(photo.box), "thumbnail": photo.thumbnail}
                for photo in self.photos
            ],
        }


def plan_photo_rotation(values, output_folder, angle, keep_icc, cancel, progress):
    if (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_ROTATE_PHOTOS
            or any(not isinstance(value, str) for value in values)):
        raise PdfMergeError("rotate_count")
    if type(angle) is not int or angle not in (90, 180, 270):
        raise PdfMergeError("angle")

    def photograph(source, signature, destination, fmt, image):
        oriented = image.size
        size = oriented if angle == 180 else oriented[::-1]
        return RotationPhoto(source, signature, destination, fmt, oriented, size)

    folder, parent, photos = _plan_photo_transform(
        values, output_folder, keep_icc, cancel, progress, "rotate", f"rotated{angle}", photograph,
    )
    return PhotoRotationPlan(folder, parent, angle, keep_icc, photos)


def _crop_box(size, ratio, anchor, path):
    width, height = size
    ratio_width, ratio_height = ratio
    # Keep the limiting side at full size; round the other side down in source pixels.
    if width * ratio_height <= height * ratio_width:
        out_width, out_height = width, width * ratio_height // ratio_width
    else:
        out_width, out_height = height * ratio_width // ratio_height, height
    if not (1 <= out_width <= width and 1 <= out_height <= height):
        raise PdfMergeError("crop_bounds", path)
    slack_x, slack_y = width - out_width, height - out_height
    left = 0 if anchor == "left" else slack_x if anchor == "right" else slack_x // 2
    top = 0 if anchor == "top" else slack_y if anchor == "bottom" else slack_y // 2
    return left, top, left + out_width, top + out_height


def plan_photo_crop(values, output_folder, ratio, anchor, keep_icc, cancel, progress):
    if (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_ROTATE_PHOTOS
            or any(not isinstance(value, str) for value in values)):
        raise PdfMergeError("crop_count")
    if (not isinstance(ratio, (list, tuple)) or len(ratio) != 2
            or any(type(side) is not int or not 1 <= side <= _STITCH_SIDE for side in ratio)):
        raise PdfMergeError("crop_ratio")
    if anchor not in _CROP_ANCHORS:
        raise PdfMergeError("crop_anchor")

    def photograph(source, signature, destination, fmt, image):
        oriented = image.size
        box = _crop_box(oriented, ratio, anchor, source)
        size = box[2] - box[0], box[3] - box[1]
        if image.mode == "I;16":
            # Pillow's reduce() fast path does not support 16-bit grayscale.
            image.thumbnail((220, 136), Image.Resampling.NEAREST, reducing_gap=None)
        else:
            image.thumbnail((220, 136))
        preview_image = nullcontext(image) if image.mode == "I;16" else image.convert("RGBA")
        with preview_image as preview, io.BytesIO() as encoded:
            preview.info.clear()
            preview.save(encoded, "PNG")
            thumbnail = b64encode(encoded.getbuffer()).decode("ascii")
        return CropPhoto(source, signature, destination, fmt, oriented, size, box, thumbnail)

    folder, parent, photos = _plan_photo_transform(
        values, output_folder, keep_icc, cancel, progress, "crop", "cropped", photograph,
    )
    return PhotoCropPlan(folder, parent, keep_icc, photos)


def _windows_font_paths():
    if os.name != "nt":
        return ()
    folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
    return tuple(folder / filename for filename in _WATERMARK_FONTS)


def _font_has_glyphs(face, text):
    from ctypes import WinDLL, create_unicode_buffer
    from ctypes.wintypes import BOOL, DWORD, HANDLE, INT, LPCWSTR, LPWSTR, WORD

    gdi = WinDLL("gdi32")
    gdi.CreateCompatibleDC.argtypes = [HANDLE]
    gdi.CreateCompatibleDC.restype = HANDLE
    gdi.DeleteDC.argtypes = [HANDLE]
    gdi.DeleteDC.restype = BOOL
    gdi.CreateFontW.argtypes = [INT] * 5 + [DWORD] * 8 + [LPCWSTR]
    gdi.CreateFontW.restype = HANDLE
    gdi.SelectObject.argtypes = [HANDLE, HANDLE]
    gdi.SelectObject.restype = HANDLE
    gdi.DeleteObject.argtypes = [HANDLE]
    gdi.DeleteObject.restype = BOOL
    gdi.GetTextFaceW.argtypes = [HANDLE, INT, LPWSTR]
    gdi.GetTextFaceW.restype = INT
    gdi.GetGlyphIndicesW.argtypes = [HANDLE, LPCWSTR, INT, (WORD * len(text)), DWORD]
    gdi.GetGlyphIndicesW.restype = DWORD

    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        return False
    font = gdi.CreateFontW(-32, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0, face)
    previous = None
    try:
        if not font:
            return False
        previous = gdi.SelectObject(dc, font)
        selected = create_unicode_buffer(64)
        names = (face.casefold(), _WATERMARK_KOREAN_FACES.get(face.casefold()))
        if (not previous or not gdi.GetTextFaceW(dc, len(selected), selected)
                or selected.value.casefold() not in names):
            return False
        indices = (WORD * len(text))()
        # Ask GDI to mark missing glyphs with 0xffff on the selected face.
        return (gdi.GetGlyphIndicesW(dc, text, len(text), indices, 1) == len(text)
                and all(index not in (0, 0xffff) for index in indices))
    finally:
        if previous:
            gdi.SelectObject(dc, previous)
        if font:
            gdi.DeleteObject(font)
        gdi.DeleteDC(dc)


def _watermark_font(text):
    if any(ord(char) > 0xffff or unicodedata.category(char).startswith("C") for char in text):
        raise PdfMergeError("watermark_glyph")
    available = False
    for path in _windows_font_paths():
        if not path.is_file():
            continue
        try:
            face, _style = ImageFont.truetype(str(path), 32).getname()
        except (OSError, ValueError):
            continue
        available = True
        if _font_has_glyphs(face, text):
            return path
    raise PdfMergeError("watermark_glyph" if available else "watermark_font")


def _watermark_options(options):
    if not isinstance(options, dict):
        raise PdfMergeError("watermark_options")
    anchor, scale, opacity, margin = (options.get(key) for key in ("anchor", "scale", "opacity", "margin"))
    if (anchor not in _WATERMARK_ANCHORS or type(scale) is not int or not 1 <= scale <= 100
            or type(opacity) is not int or not 1 <= opacity <= 100 or type(margin) is not int or not 0 <= margin <= 25):
        raise PdfMergeError("watermark_options")
    mode = options.get("mode")
    if mode == "text":
        value, color = options.get("text"), options.get("color")
        if not isinstance(value, str) or len(value) > 80 or not value.strip():
            raise PdfMergeError("watermark_text")
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise PdfMergeError("watermark_options")
        text = unicodedata.normalize("NFC", value.strip())
        return WatermarkOptions(anchor, scale, opacity, margin, color, text, _watermark_font(text), None, None)
    if mode == "logo" and isinstance(options.get("logo"), str) and options["logo"]:
        logo = _file_safety._absolute_path(options["logo"])
        if logo.suffix.lower() != ".png":
            raise PdfMergeError("watermark_logo", logo)
        signature = fingerprint(_file_safety._path_info(logo))
        if signature[3] > _WATERMARK_LOGO_BYTES:
            raise PdfMergeError("watermark_limit", logo)
        return WatermarkOptions(anchor, scale, opacity, margin, "", "", None, logo, signature)
    raise PdfMergeError("watermark_logo" if mode == "logo" else "watermark_options")


def _text_watermark(options, target, source):
    try:
        reference = ImageFont.truetype(str(options.font), 128)
        left, top, right, bottom = reference.getbbox(options.text)
        longest = max(right - left, bottom - top)
        if not longest:
            raise PdfMergeError("watermark_glyph", source)
        font = reference.font_variant(size=max(1, target * 128 // longest))
        left, top, right, bottom = font.getbbox(options.text)
    except (OSError, ValueError) as exc:
        raise PdfMergeError("watermark_font", source) from exc
    width, height = right - left, bottom - top
    if min(width, height) < 1 or width * height > _WATERMARK_LAYER_PIXELS:
        raise PdfMergeError("watermark_bounds", source)
    layer = Image.new("RGBA", (width, height), options.color)
    with Image.new("L", layer.size) as mask:
        ImageDraw.Draw(mask).text((-left, -top), options.text, font=font, fill=255)
        layer.putalpha(mask)
    return layer


@contextmanager
def _watermark_layer(size, options, logo, source):
    target = min(size) * options.scale // 100
    if target < 1:
        raise PdfMergeError("watermark_bounds", source)
    with (_text_watermark(options, target, source) if logo is None else nullcontext(logo)) as mark:
        longest = max(mark.size)
        if logo is None:
            target = min(target, longest)
        layer_size = tuple(side * target // longest for side in mark.size)
        if min(layer_size) < 1:
            raise PdfMergeError("watermark_bounds", source)
        if layer_size[0] * layer_size[1] > _WATERMARK_LAYER_PIXELS:
            raise PdfMergeError("watermark_limit", source)
        with (mark.copy() if mark.size == layer_size else mark.resize(layer_size, Image.Resampling.LANCZOS)) as layer:
            # This is the only opacity multiplication. Source-over consumes the resulting alpha once.
            with layer.getchannel("A") as alpha, alpha.point([
                (value * options.opacity + 50) // 100 for value in range(256)
            ]) as effective:
                if not effective.getbbox():
                    raise PdfMergeError("watermark_empty", source)
                layer.putalpha(effective)
            yield layer


def _watermark_box(size, layer_size, options, source):
    width, height = size
    mark_width, mark_height = layer_size
    extra_x, extra_y = width - mark_width, height - mark_height
    margin = min(size) * options.margin // 100
    if options.anchor == "center":
        x, y = extra_x // 2, extra_y // 2
    else:
        x = margin if options.anchor.endswith("left") else extra_x - margin
        y = margin if options.anchor.startswith("top") else extra_y - margin
    if not (0 <= x <= extra_x and 0 <= y <= extra_y):
        raise PdfMergeError("watermark_bounds", source)
    return x, y, x + mark_width, y + mark_height


def _compose_watermark(source, layer, box, fmt):
    result = source.convert("RGBA" if fmt != "JPEG" and source.has_transparency_data else "RGB")
    result.info.clear()
    try:
        with (result.crop(box) as region, region.convert("RGBA") as background,
              Image.alpha_composite(background, layer) as composite):
            result.paste(composite, box[:2])
    except BaseException:
        result.close()
        raise
    return result


def _open_watermark_logo(options, checkpoint):
    if options.logo is None:
        return nullcontext()
    return _open_still_photo(options.logo, options.logo_signature, _WATERMARK_LAYER_PIXELS, checkpoint,
                             operation="watermark")


def plan_photo_watermark(values, output_folder, options, keep_icc, cancel, progress):
    if (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_ROTATE_PHOTOS
            or any(not isinstance(value, str) for value in values)):
        raise PdfMergeError("watermark_count")
    if not PILLOW_AVAILABLE:
        raise PdfMergeError("watermark_dependency")
    options = _watermark_options(options)

    def checkpoint():
        _file_safety._check_cancel(cancel)

    def photograph(source, signature, destination, fmt, image):
        with _watermark_layer(image.size, options, logo, source) as layer:
            box = _watermark_box(image.size, layer.size, options, source)
            digest = _stitch_pixel_digest(layer, checkpoint)
            with _compose_watermark(image, layer, box, fmt) as rendered, io.BytesIO() as encoded:
                rendered.thumbnail((220, 136))
                rendered.info.clear()
                rendered.save(encoded, "PNG")
                thumbnail = b64encode(encoded.getbuffer()).decode("ascii")
        return WatermarkPhoto(source, signature, destination, fmt, image.size, image.size, box, digest, thumbnail)

    checkpoint()
    with _open_watermark_logo(options, checkpoint) as asset, (
        asset.convert("RGBA") if asset is not None else nullcontext()
    ) as logo:
        folder, parent, photos = _plan_photo_transform(
            values, output_folder, keep_icc, cancel, progress, "watermark", "watermarked", photograph,
            extra_bytes=options.logo_signature[3] if options.logo_signature else 0,
            extra_pixels=logo.width * logo.height if logo is not None else 0,
        )
    return PhotoWatermarkPlan(folder, parent, keep_icc, options, photos)


def _plan_photo_transform(values, output_folder, keep_icc, cancel, progress, operation, suffix, photograph,
                          *, extra_bytes=0, extra_pixels=0):
    if type(keep_icc) is not bool:
        raise PdfMergeError(f"{operation}_icc")
    if not PILLOW_AVAILABLE:
        raise PdfMergeError(f"{operation}_dependency")

    def checkpoint():
        _file_safety._check_cancel(cancel)

    folder = _file_safety._absolute_path(output_folder)
    parent = fingerprint(_file_safety._path_info(folder, directory=True))[:2]
    inputs, output_names, identities = [], set(), set()
    total_bytes = extra_bytes
    for value in values:
        checkpoint()
        source = _file_safety._absolute_path(value)
        fmt = _TARGET_INPUT_FORMATS.get(source.suffix.lower())
        if fmt is None:
            raise PdfMergeError(f"{operation}_format", source)
        if fmt == "WEBP" and not features.check("webp"):
            raise PdfMergeError(f"{operation}_dependency", source)
        signature = fingerprint(_file_safety._path_info(source))
        if signature[:2] in identities:
            raise PdfMergeError("same", source)
        identities.add(signature[:2])
        total_bytes += signature[3]
        if total_bytes > _STITCH_INPUT_BYTES:
            raise PdfMergeError(f"{operation}_limit", source)
        destination = _file_safety._absolute_path(str(folder / f"{source.stem}_{suffix}{source.suffix}"))
        if destination in output_names:
            raise PdfMergeError(f"{operation}_name", destination)
        output_names.add(destination)
        inputs.append((source, signature, destination, fmt))

    photos = []
    remaining_pixels = _PRIVACY_TOTAL_PIXELS - extra_pixels
    for source, signature, destination, fmt in inputs:
        checkpoint()
        _file_safety._destination(destination, identities, parent, _file_safety._DISK_RESERVE)
        progress(f"{operation}_read", len(photos), source.name)
        with _open_still_photo(source, signature, remaining_pixels, checkpoint, operation=operation) as image:
            _selected_privacy_icc(image, fmt, keep_icc, source, operation=operation)
            remaining_pixels -= image.width * image.height
            photos.append(photograph(source, signature, destination, fmt, image))
    checkpoint()
    return folder, parent, tuple(photos)


def _check_rotated_positions(source, rotated, angle, destination):
    width, height = source.size
    positions = {
        90: lambda x, y: (height - 1 - y, x),
        180: lambda x, y: (width - 1 - x, height - 1 - y),
        270: lambda x, y: (y, width - 1 - x),
    }[angle]
    for x in (0, width // 2, width - 1):
        for y in (0, height // 2, height - 1):
            if source.getpixel((x, y)) != rotated.getpixel(positions(x, y)):
                raise PdfMergeError("rotate_verify", destination)


def _rotation_png_digest(image, checkpoint):
    if image.mode != "P":
        return _stitch_pixel_digest(image, checkpoint)
    digest = hashlib.sha256()
    for top in range(0, image.height, 32):
        checkpoint()
        with image.crop((0, top, image.width, min(top + 32, image.height))) as strip, strip.convert("RGBA") as pixels:
            digest.update(pixels.tobytes())
    return digest.digest()


def _write_rotated_photo(photo, plan, limit, checkpoint, verifying, on_stage_left):
    turns = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}

    def transform(image):
        return image.transpose(turns[plan.angle])

    def verify(source, rotated):
        _check_rotated_positions(source, rotated, plan.angle, photo.destination)

    return _write_transformed_photo(photo, plan, limit, checkpoint, verifying, on_stage_left, "rotate", transform, verify)


def _write_cropped_photo(photo, plan, limit, checkpoint, verifying, on_stage_left):
    left, top, right, bottom = photo.box
    if not (0 <= left < right <= photo.oriented[0] and 0 <= top < bottom <= photo.oriented[1]):
        raise PdfMergeError("crop_verify", photo.destination)

    def transform(image):
        return image.crop(photo.box)

    def verify(source, cropped):
        for x, y in ((0, 0), (cropped.width - 1, 0), (0, cropped.height - 1),
                     (cropped.width - 1, cropped.height - 1)):
            if source.getpixel((left + x, top + y)) != cropped.getpixel((x, y)):
                raise PdfMergeError("crop_verify", photo.destination)
        for y in range(0, cropped.height, 32):
            checkpoint()
            end = min(cropped.height, y + 32)
            with (source.crop((left, top + y, right, top + end)) as expected,
                  cropped.crop((0, y, cropped.width, end)) as actual):
                if actual.tobytes() != expected.tobytes():
                    raise PdfMergeError("crop_verify", photo.destination)

    return _write_transformed_photo(photo, plan, limit, checkpoint, verifying, on_stage_left, "crop", transform, verify)


def _verify_watermark_pixels(source, result, layer, box, checkpoint, destination):
    left, top, right, bottom = box
    for y in range(0, source.height, 32):
        checkpoint()
        end = min(source.height, y + 32)
        start_mark, end_mark = max(y, top), min(end, bottom)
        with (source.crop((0, y, source.width, end)) as strip,
              strip.convert(result.mode) as expected,
              result.crop((0, y, result.width, end)) as actual):
            if start_mark < end_mark:
                with (layer.crop((0, start_mark - top, right - left, end_mark - top)) as mark,
                      expected.crop((left, start_mark - y, right, end_mark - y)) as region,
                      region.convert("RGBA") as background,
                      Image.alpha_composite(background, mark) as composite):
                    expected.paste(composite, (left, start_mark - y))
            if expected.tobytes() != actual.tobytes():
                raise PdfMergeError("watermark_verify", destination)


def _write_watermarked_photo(photo, plan, logo, limit, checkpoint, verifying, on_stage_left):
    options = plan.options
    with _watermark_layer(photo.oriented, options, logo, photo.source) as layer:
        if (_watermark_box(photo.oriented, layer.size, options, photo.source) != photo.box
                or _stitch_pixel_digest(layer, checkpoint) != photo.layer_digest):
            raise PdfMergeError("watermark_verify", photo.destination)

        def transform(source):
            return _compose_watermark(source, layer, photo.box, photo.format)

        def verify(source, result):
            _verify_watermark_pixels(source, result, layer, photo.box, checkpoint, photo.destination)

        inputs = {options.logo: options.logo_signature} if options.logo else {}
        return _write_transformed_photo(photo, plan, limit, checkpoint, verifying, on_stage_left,
                                        "watermark", transform, verify, extra_sources=inputs)


def _write_transformed_photo(photo, plan, limit, checkpoint, verifying, on_stage_left,
                             operation, transform, verify_transform, *, extra_sources=None):
    fmt, destination = photo.format, photo.destination
    alpha = pixels = None
    with _open_still_photo(photo.source, photo.signature, _STITCH_PHOTO_PIXELS, checkpoint,
                           operation=operation) as image, transform(image) as transformed:
        if image.size != photo.oriented:
            raise PdfMergeError("changed", photo.source)
        if transformed.size != photo.size:
            raise PdfMergeError(f"{operation}_verify", destination)
        verify_transform(image, transformed)
        profile = _selected_privacy_icc(image, fmt, plan.keep_icc, photo.source, operation=operation)
        transparency = transformed.info.get("transparency") if fmt == "PNG" else None
        mode = transformed.mode
        if fmt == "PNG":
            pixels = _rotation_png_digest(transformed, checkpoint)
        elif fmt == "WEBP" and mode == "RGBA":
            with transformed.getchannel("A") as channel:
                if channel.getextrema()[0] < 255:
                    alpha = _stitch_pixel_digest(channel, checkpoint)
        transformed.info.clear()
        settings = {"icc_profile": profile} if profile is not None else {}
        if fmt in ("JPEG", "WEBP"):
            settings["quality"] = 90
        if fmt == "WEBP":
            settings.update(alpha_quality=100, method=3)
        if transparency is not None:
            settings["transparency"] = transparency
        with io.BytesIO() as encoded, _file_safety._BoundedPdf(encoded, limit) as stream:
            checkpoint()
            transformed.save(stream, fmt, **settings)
            stream.flush()
            data = encoded.getvalue()

    def verify(saved):
        try:
            with Image.open(saved, formats=[fmt]) as result:
                if (result.format != fmt or result.size != photo.size or getattr(result, "n_frames", 1) != 1
                        or result.getexif() or {"exif", "xmp", "photoshop", "iptc"}.intersection(result.info)
                        or (fmt == "PNG" and getattr(result, "text", {}))):
                    raise ValueError("Unexpected output metadata or image")
                result.load()
                if result.info.get("icc_profile") != profile:
                    raise PdfMergeError(f"{operation}_icc", destination)
                if fmt == "PNG" and (result.mode != mode or _rotation_png_digest(result, checkpoint) != pixels
                                     or (mode != "P" and result.info.get("transparency") != transparency)):
                    raise ValueError("Changed PNG pixels or transparency")
                if alpha is not None:
                    if result.mode != "RGBA":
                        raise ValueError("Missing transparency")
                    with result.getchannel("A") as channel:
                        if _stitch_pixel_digest(channel, checkpoint) != alpha:
                            raise ValueError("Changed transparency")
            if fmt in ("JPEG", "WEBP"):
                saved.seek(0)
                inspect = _clean_jpeg_icc if fmt == "JPEG" else _clean_webp_icc
                if inspect(saved.read()) != profile:
                    raise PdfMergeError(f"{operation}_icc", destination)
        except (OSError, ValueError, SyntaxError, OverflowError) as exc:
            raise PdfMergeError(f"{operation}_verify", destination) from exc

    sources = {photo.source: photo.signature}
    sources.update(extra_sources or {})
    actual = _publish_encoded_image(data, destination, plan.parent, sources, operation,
                                    checkpoint, verifying, verify, on_stage_left=on_stage_left)
    return actual, profile is not None


def rotate_photos(plan, cancel, progress):
    return _transform_photos(plan, cancel, progress, "rotate", _write_rotated_photo)


def crop_photos(plan, cancel, progress):
    return _transform_photos(plan, cancel, progress, "crop", _write_cropped_photo)


def watermark_photos(plan, cancel, progress):
    logo = None
    with ExitStack() as resources:
        def write(photo, settings, limit, checkpoint, verifying, on_stage_left):
            nonlocal logo
            if logo is None and plan.options.logo is not None:
                with _open_watermark_logo(plan.options, checkpoint) as asset:
                    logo = resources.enter_context(asset.convert("RGBA"))
            return _write_watermarked_photo(photo, settings, logo, limit, checkpoint, verifying, on_stage_left)

        return _transform_photos(plan, cancel, progress, "watermark", write)


def _transform_photos(plan, cancel, progress, operation, write_photo):
    completed = []
    kept = 0
    remaining_bytes = _PRIVACY_BATCH_BYTES
    temporary = {"state": "none", "path": ""}
    identities = {photo.signature[:2] for photo in plan.photos}

    def checkpoint():
        _file_safety._check_cancel(cancel)

    try:
        for photo in plan.photos:
            checkpoint()
            limit = min(remaining_bytes, _PRIVACY_IMAGE_BYTES)
            if not limit:
                raise PdfMergeError(f"{operation}_limit", photo.source)
            _file_safety._destination(photo.destination, identities, plan.parent, limit + _file_safety._DISK_RESERVE)
            index = len(completed)
            progress(f"{operation}_write", index, photo.source.name)
            actual, retained = write_photo(
                photo, plan, limit, checkpoint,
                lambda count=index, name=photo.destination.name: progress(f"{operation}_verify", count, name),
                temporary.update,
            )
            remaining_bytes -= actual
            kept += int(retained)
            completed.append(photo.destination.name)
        result = {"status": "done"}
    except PdfMergeError as exc:
        result = {"status": "cancelled" if exc.code == "cancelled" else "failed",
                  "error": f"{operation}_limit" if exc.code == "limit" else exc.code, "file": exc.file}
    except MemoryError:
        result = {"status": "failed", "error": f"{operation}_limit"}
    except Exception:  # noqa: BLE001 - Keep progress and pending items even if the encoder fails.
        result = {"status": "failed", "error": "io"}
    return result | {"completed": len(completed), "saved": completed, "icc_kept": kept, "temporary": temporary,
                     "pending": [photo.source.name for photo in plan.photos[len(completed):]]}
