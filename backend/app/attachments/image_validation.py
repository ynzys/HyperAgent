from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener


MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
SUPPORTED_IMAGE_FORMATS = {
    "PNG": ("image/png", ".png"),
    "JPEG": ("image/jpeg", ".jpg"),
    "WEBP": ("image/webp", ".webp"),
    "HEIF": ("image/jpeg", ".jpg"),
    "HEIC": ("image/jpeg", ".jpg"),
}

register_heif_opener()


class InvalidImage(ValueError):
    """The supplied attachment is not a supported, safe-to-process image."""


@dataclass(frozen=True)
class NormalizedImage:
    content: bytes
    media_type: str
    extension: str
    width: int
    height: int


def normalize_image(content: bytes) -> NormalizedImage:
    """Validate and re-encode a user image, stripping EXIF and other metadata."""

    if not content:
        raise InvalidImage("Select a non-empty image file")
    if len(content) > MAX_IMAGE_BYTES:
        raise InvalidImage("Images must be 20 MiB or smaller")

    try:
        with Image.open(BytesIO(content)) as probe:
            probe.verify()
        with Image.open(BytesIO(content)) as source:
            image_format = source.format or ""
            supported = SUPPORTED_IMAGE_FORMATS.get(image_format.upper())
            if supported is None:
                raise InvalidImage("Only PNG, JPEG, WebP, and iPhone HEIC/HEIF images are supported")
            width, height = source.size
            if width < 1 or height < 1 or width * height > MAX_IMAGE_PIXELS:
                raise InvalidImage("Image dimensions exceed the 20 megapixel limit")
            # Reject oversized images before decoding pixels into memory.
            source.load()

            # Re-encoding intentionally removes EXIF, including GPS metadata.
            image = ImageOps.exif_transpose(source)
            media_type, extension = supported
            output_format = "JPEG" if image_format.upper() in {"HEIF", "HEIC"} else image_format.upper()
            if output_format == "JPEG" and image.mode not in {"RGB", "L"}:
                image = image.convert("RGB")
            output = BytesIO()
            save_options = {"format": output_format}
            if output_format == "JPEG":
                save_options.update({"quality": 92, "optimize": True})
            image.save(output, **save_options)
            normalized = output.getvalue()
    except Image.DecompressionBombError as exc:
        raise InvalidImage("Image dimensions exceed the 20 megapixel limit") from exc
    except (OSError, UnidentifiedImageError, ValueError, SyntaxError) as exc:
        if isinstance(exc, InvalidImage):
            raise
        raise InvalidImage("The selected file is not a readable image") from exc

    if len(normalized) > MAX_IMAGE_BYTES:
        raise InvalidImage("The normalized image exceeds the 20 MiB limit")
    return NormalizedImage(
        content=normalized,
        media_type=media_type,
        extension=extension,
        width=width,
        height=height,
    )
