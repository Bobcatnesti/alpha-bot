"""Image preprocessing variants fed to the OCR engines (Pillow only)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps


def load_image(path: str | Path) -> Image.Image:
    """Load + apply EXIF orientation. Returns an RGB image."""
    with Image.open(path) as im:
        im.load()
        im = ImageOps.exif_transpose(im)
        return im.convert("RGB")


def base_variant(image: Image.Image, max_side: int = 2200) -> Image.Image:
    """Grayscale + autocontrast, downscaled to a sane OCR size."""
    gray = ImageOps.autocontrast(image.convert("L"))
    if max(gray.size) > max_side:
        gray.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return gray


def threshold_variant(gray: Image.Image, cutoff: int = 170) -> Image.Image:
    return gray.point(lambda p: 255 if p > cutoff else 0)


def rotated(image: Image.Image, degrees: int) -> Image.Image:
    return image.rotate(degrees, expand=True, fillcolor=255)


def variants(image: Image.Image) -> list[tuple[str, Image.Image]]:
    """Ordered (name, image) variants: base first, then rescue variants."""
    base = base_variant(image)
    return [
        ("base", base),
        ("threshold", threshold_variant(base)),
        ("rot90", rotated(base, 90)),
        ("rot180", rotated(base, 180)),
        ("rot270", rotated(base, 270)),
    ]
