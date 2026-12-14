"""Image preprocessing variants fed to the OCR engines (Pillow only)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageFilter, ImageOps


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


def equalize_variant(gray: Image.Image) -> Image.Image:
    """Histogram equalization — rescues unevenly lit phone photos."""
    return ImageOps.equalize(gray)


def sharpen_variant(gray: Image.Image) -> Image.Image:
    return gray.filter(ImageFilter.UnsharpMask(radius=2, percent=180, threshold=2))


def median_variant(gray: Image.Image) -> Image.Image:
    """Median denoise for grainy/compressed phone photos."""
    return gray.filter(ImageFilter.MedianFilter(size=3))


def upscale_variant(gray: Image.Image) -> Image.Image:
    w, h = gray.size
    return gray.resize((w * 2, h * 2), Image.Resampling.LANCZOS)


def rotated(image: Image.Image, degrees: int) -> Image.Image:
    return image.rotate(degrees, expand=True, fillcolor=255)


def variants(image: Image.Image) -> list[tuple[str, Image.Image]]:
    """Ordered (name, image) variants: base first, then rescue variants.

    Dirty phone photos are the norm, so the rescue list is deliberately long:
    contrast/threshold/sharpen/denoise/upscale for quality problems, and
    small-angle deskews plus quarter-turns for orientation problems. The
    extractor stops early as soon as a variant reads cleanly, so clean photos
    only ever pay for the base pass.
    """
    base = base_variant(image)
    out: list[tuple[str, Image.Image]] = [
        ("base", base),
        ("equalize", equalize_variant(base)),
        ("threshold", threshold_variant(base, 170)),
        ("threshold140", threshold_variant(base, 140)),
        ("threshold200", threshold_variant(base, 200)),
        ("sharpen", sharpen_variant(base)),
        ("median", median_variant(base)),
    ]
    if max(base.size) < 1500:
        out.append(("upscale", upscale_variant(base)))
    out += [
        ("rot+10", rotated(base, 10)),
        ("rot-10", rotated(base, -10)),
        ("rot+5", rotated(base, 5)),
        ("rot-5", rotated(base, -5)),
        ("rot90", rotated(base, 90)),
        ("rot180", rotated(base, 180)),
        ("rot270", rotated(base, 270)),
    ]
    return out
