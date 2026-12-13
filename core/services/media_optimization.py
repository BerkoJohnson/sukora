"""Image compression and thumbnail rendering helpers for student photos."""

from __future__ import annotations

import io
import posixpath
from pathlib import Path

from django.core.cache import cache
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

THUMBNAIL_CACHE_TTL_SECONDS = 3600


def _has_alpha_channel(image: Image.Image) -> bool:
    return image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    )


def optimize_student_photo(
    photo_field_file,
    *,
    max_dimension: int = 800,
    jpeg_quality: int = 82,
) -> None:
    """Downscale and compress newly uploaded student portraits before storage save."""
    if not photo_field_file or getattr(photo_field_file, "_committed", True):
        return

    file_obj = getattr(photo_field_file, "file", photo_field_file)
    if hasattr(file_obj, "seek"):
        file_obj.seek(0)
    original_bytes = file_obj.read()
    if hasattr(file_obj, "seek"):
        file_obj.seek(0)
    if not original_bytes:
        return

    try:
        with Image.open(io.BytesIO(original_bytes)) as img:
            exif_orientation = img.getexif().get(274, 1)
            was_transposed = exif_orientation not in (1, None)
            processed = ImageOps.exif_transpose(img)
            was_resized = (
                processed.width > max_dimension or processed.height > max_dimension
            )
            if was_resized:
                processed.thumbnail(
                    (max_dimension, max_dimension),
                    Image.Resampling.LANCZOS,
                )

            buffer = io.BytesIO()
            if _has_alpha_channel(processed):
                processed.save(buffer, format="PNG", optimize=True)
                target_ext = ".png"
            else:
                rgb_image = (
                    processed.convert("RGB")
                    if processed.mode != "RGB"
                    else processed
                )
                rgb_image.save(
                    buffer,
                    format="JPEG",
                    quality=jpeg_quality,
                    optimize=True,
                    progressive=True,
                )
                target_ext = ".jpg"
    except (UnidentifiedImageError, OSError, ValueError):
        return

    optimized_bytes = buffer.getvalue()
    if not (
        len(optimized_bytes) < len(original_bytes) or was_resized or was_transposed
    ):
        return

    base_name = posixpath.basename(photo_field_file.name or "student-photo.jpg")
    new_name = Path(base_name).with_suffix(target_ext).name
    replacement = ContentFile(optimized_bytes, name=new_name)
    replacement._is_photo_validated = True
    photo_field_file.file = replacement
    photo_field_file.name = new_name
    photo_field_file._committed = False


def render_student_photo_thumbnail(
    student,
    *,
    size: int = 160,
    quality: int = 78,
) -> tuple[bytes, str]:
    """Return a center-cropped JPEG thumbnail for *student*, cached in Redis/LocMem."""
    cache_key = f"student_photo_thumb:{student.pk}:{student.photo.name}:{size}"
    cached = cache.get(cache_key)
    if (
        isinstance(cached, tuple)
        and len(cached) == 2
        and isinstance(cached[0], (bytes, bytearray))
    ):
        return bytes(cached[0]), str(cached[1])

    with student.photo.open("rb") as photo_handle:
        raw_bytes = photo_handle.read()

    with Image.open(io.BytesIO(raw_bytes)) as img:
        processed = ImageOps.exif_transpose(img)
        if _has_alpha_channel(processed):
            rgba = processed.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            rgb_image = background
        elif processed.mode != "RGB":
            rgb_image = processed.convert("RGB")
        else:
            rgb_image = processed

        thumb = ImageOps.fit(
            rgb_image,
            (size, size),
            method=Image.Resampling.LANCZOS,
        )
        buffer = io.BytesIO()
        thumb.save(buffer, format="JPEG", quality=quality, optimize=True)

    result = (buffer.getvalue(), "image/jpeg")
    cache.set(cache_key, result, timeout=THUMBNAIL_CACHE_TTL_SECONDS)
    return result
