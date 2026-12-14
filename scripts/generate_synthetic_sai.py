#!/usr/bin/env python3
"""Generate synthetic SAI test data (fake identities only — no real student data).

Creates, under test-data/synthetic/ (git-ignored):
  - dirty/   phone-photo style transforms of a fake Student Assessment Invoice
             (blur, dark, glare, skew, perspective, crops, receipt covering, ...)
  - wrong/   non-SAI documents (ID card, receipts, portal screenshot, ...)
  - manifest.json with per-case expected routing + the fake identity ground truth
  - contact sheets (dirty_contact.jpg / wrong_contact.jpg) for eyeballing

Usage:  uv run python scripts/generate_synthetic_sai.py [--out test-data/synthetic]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

W, H = 1800, 2200
BG = (206, 239, 233)
INK = (25, 35, 40)

BRANCHES = [
    ("ORTIGAS-CAINTA", "ortigas-cainta.sti.edu.ph"),
    ("CUBAO", "cubao.sti.edu.ph"),
    ("MAKATI", "makati.sti.edu.ph"),
    ("PASAY", "pasay.sti.edu.ph"),
    ("COMMONWEALTH", "commonwealth.sti.edu.ph"),
]
NAMES = [
    ("DELA CRUZ", "JUAN D."), ("SANTOS", "MARIA CLARA S."), ("REYES", "JOSE R."),
    ("GARCIA", "ANNA L."), ("MENDOZA", "CARLOS P."), ("TOMAS", "ANA MAY T."),
    ("ANDRADE", "PAOLO M."), ("CASTILLO", "JENNY R."), ("FLORES", "MARK V."),
    ("RAMOS", "JOANA B."), ("AQUINO", "RICARDO S."), ("NAVARRO", "ELLA F."),
    ("SALAZAR", "KYLE J."), ("MERCADO", "ROSE ANN D."), ("AGUILAR", "Vince C."),
    ("CORTES", "MAY A."), ("PASCUAL", "RENATO G."), ("VELASCO", "IRINE A."),
    ("DOMINGO", "JOSHUA P."), ("SY", "GRACE L."),
]
PROGRAMS = ["BSIT, 1st Year", "BSCS, 2nd Year", "BSBA, 1st Year", "BSHM, 3rd Year", "BEED, 4th Year"]
TERMS = ["2025-2026, 1st Term", "2025-2026, 2nd Term", "2024-2025, 1st Term"]
COURSES = [
    ("CITE1003", "COMPUTER PROGRAMMING 1", "BSIT 1-104"),
    ("GEDC1002", "THE CONTEMPORARY WORLD", "BSIT 1-104"),
    ("CITE1004", "INTRODUCTION TO COMPUTING", "BSCS 2-201"),
    ("GEDC1008", "UNDERSTANDING THE SELF", "BEED 3-102"),
]


def find_font(bold: bool = False, size: int = 32) -> ImageFont.FreeTypeFont:
    candidates = (
        [r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf"]
        if bold else
        [r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\calibri.ttf"]
    ) + [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    return find_font(bold, size)


def make_identities(count: int) -> list[dict]:
    rng = random.Random(20261214)
    out = []
    for i in range(count):
        surname, given = NAMES[i % len(NAMES)]
        branch, domain = BRANCHES[i % len(BRANCHES)]
        number = f"02{100000000 + i * 137 + rng.randint(0, 97):09d}"[:11]
        email_local = f"{surname.replace(' ', '')}.{number[-6:]}".lower()
        birth = f"19{rng.randint(90, 99)}{rng.randint(1, 12):02d}{rng.randint(1, 28):02d}"
        out.append({
            "student_name": f"{surname}, {given}",
            "student_number": number,
            "school_email": f"{email_local}@{domain}",
            "program": PROGRAMS[i % len(PROGRAMS)],
            "school_year_term": TERMS[i % len(TERMS)],
            "branch": branch,
            "date": f"NOV-0{1 + i % 9}-2025",
            "password_fake": f"{surname.split()[0].title()}{birth}",
            "address_fake": f"BLK {i + 1} SAMPLE ST, QUEZON CITY",
        })
    return out


def make_sai(ident: dict) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    # Header
    d.rectangle([50, 45, 380, 185], fill=(92, 112, 124))
    d.text((75, 85), "STI", font=font(True, 72), fill=(235, 245, 240))
    d.text((410, 50), "STI EDUCATION SERVICES GROUP, INC.", font=font(True, 36), fill=INK)
    d.text((410, 95), f"STI COLLEGE {ident['branch']}", font=font(True, 36), fill=INK)
    d.text((410, 140), "SAMPLE AVENUE EXTENSION, CITY, 1900 RIZAL", font=font(False, 26), fill=INK)
    d.rectangle([1330, 45, 1750, 115], fill=(15, 15, 15))
    d.text((1370, 70), "STUDENT ASSESSMENT INVOICE", font=font(False, 27), fill=(255, 255, 255))
    d.line([50, 205, 1750, 205], fill=INK, width=4)

    left = [
        ("STUDENT NAME:", ident["student_name"]),
        ("STUDENT NUMBER:", ident["student_number"]),
        ("ADDRESS:", ident["address_fake"]),
        ("MS OFFICE:", ident["school_email"].upper()),
    ]
    right = [
        ("PROGRAM / YEAR LEVEL:", ident["program"]),
        ("SCHOOL YEAR AND TERM:", ident["school_year_term"]),
        ("DATE:", ident["date"]),
        ("PASSWORD:", ident["password_fake"]),
    ]
    for i, (label, value) in enumerate(left):
        y = 240 + i * 62
        d.text((60, y), label, font=font(True, 27), fill=INK)
        d.text((380, y), value, font=font(False, 28), fill=INK)
    for i, (label, value) in enumerate(right):
        y = 240 + i * 62
        d.text((1040, y), label, font=font(True, 25), fill=INK)
        d.text((1390, y), value, font=font(False, 27), fill=INK)

    def band(y, title):
        d.rectangle([50, y, 1750, y + 44], fill=(15, 15, 15))
        d.text((800, y + 8), title, font=font(True, 28), fill=(255, 255, 255))

    band(540, "PARTICULARS")
    items = ["REGISTRATION FEE", "TUITION FEE", "OTHER SCHOOL FEE", "MISCELLANEOUS FEE", "COURSE FEE"]
    amounts = ["754.00", "21,930.00", "8,313.00", "2,295.00", "0.00"]
    for i, (item, amt) in enumerate(zip(items, amounts)):
        y = 600 + i * 36
        d.text((60, y), f"{ident['branch']}- SAMPLE- {item}", font=font(False, 25), fill=INK)
        d.text((1580, y), amt, font=font(False, 25), fill=INK)
    d.text((1050, 800), "VAT EXEMPT SALES", font=font(False, 25), fill=INK)
    d.text((1580, 800), "33,292.00", font=font(False, 25), fill=INK)
    d.text((1050, 840), "NET BALANCE", font=font(True, 25), fill=INK)
    d.text((1580, 840), "33,292.00", font=font(True, 25), fill=INK)

    band(920, "ASSESSMENT DETAILS")
    details = [("MODE OF PAYMENT", "LOW DOWNPAYMENT"), ("GROSS ASSESSMENT", "PHP  33,292.00"),
               ("PAYMENT", "PHP  (16,330.00)"), ("NET ASSESSMENT", "26,713.00")]
    for i, (a, b) in enumerate(details):
        y = 980 + i * 38
        d.text((60, y), a, font=font(False, 25), fill=INK)
        d.text((1050, y), b, font=font(False, 25), fill=INK)

    band(1180, "PAYMENT SCHEDULE")
    for i in range(5):
        y = 1240 + i * 36
        d.text((300, y), f"2025/0{i + 7}/28", font=font(False, 24), fill=INK)
        d.text((750, y), f"{i + 1}TH PAYMENT: TERM {i + 1}", font=font(False, 24), fill=INK)

    # Course table
    y = 1480
    d.rectangle([50, y, 1750, y + 40], fill=(15, 15, 15))
    for x, t in [(70, "COURSE CODE"), (420, "COURSE DESCRIPTION"), (1500, "SECTION")]:
        d.text((x, y + 8), t, font=font(True, 24), fill=(255, 255, 255))
    for i, (code, desc, sec) in enumerate(COURSES):
        yy = y + 55 + i * 40
        d.text((70, yy), code, font=font(False, 24), fill=INK)
        d.text((420, yy), desc, font=font(False, 24), fill=INK)
        d.text((1500, yy), sec, font=font(False, 24), fill=INK)
        d.line([50, yy + 34, 1750, yy + 34], fill=(90, 110, 105), width=2)
    # Signature squiggle + seal
    pts = [(250, 1850), (330, 1790), (390, 1900), (460, 1810), (540, 1890), (620, 1830)]
    d.line(pts, fill=INK, width=4)
    d.line([230, 1920, 640, 1920], fill=INK, width=3)
    d.text((240, 1930), "STUDENT NAME AND SIGNATURE", font=font(True, 22), fill=INK)
    cx, cy, r = 1520, 1950, 150
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(30, 60, 90), width=5)
    d.text((cx - 105, cy - 18), f"STI {ident['branch']}", font=font(True, 22), fill=(30, 60, 90))
    d.text((cx - 70, cy + 16), "NOV 06 2025", font=font(False, 24), fill=(30, 60, 90))
    d.text((60, 2080), "*THIS IS GENERATED DOCUMENT (SYNTHETIC TEST DATA)", font=font(True, 24), fill=INK)
    return img


# --- dirty transforms -------------------------------------------------------

def _perspective_coeffs(dst, src):
    matrix = []
    for p1, p2 in zip(src, dst):
        matrix.append([p1[0], p1[1], 1, 0, 0, 0, -p2[0] * p1[0], -p2[0] * p1[1], p2[0]])
        matrix.append([0, 0, 0, p1[0], p1[1], 1, -p2[0] * p1[1], -p2[0] * p1[1], p2[1]])
    # Gaussian elimination (8x8)
    n = 8
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(matrix[r][i]))
        matrix[i], matrix[pivot] = matrix[pivot], matrix[i]
        div = matrix[i][i]
        matrix[i] = [v / div for v in matrix[i]]
        for r in range(n):
            if r != i:
                factor = matrix[r][i]
                matrix[r] = [rv - factor * iv for rv, iv in zip(matrix[r], matrix[i])]
    return [matrix[i][-1] for i in range(n)]


def t_blur(r):
    return lambda im: im.filter(ImageFilter.GaussianBlur(radius=r))


def t_bright(factor):
    return lambda im: ImageEnhance.Brightness(im).enhance(factor)


def t_glare(im: Image.Image) -> Image.Image:
    overlay = Image.new("RGB", im.size, (255, 255, 255))
    mask = Image.new("L", im.size, 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([im.width * 0.25, -100, im.width * 1.1, im.height * 0.55], fill=170)
    mask = mask.filter(ImageFilter.GaussianBlur(120))
    return Image.composite(overlay, im, mask)


def t_half_shadow_sun(im: Image.Image) -> Image.Image:
    # Sunlight photo: one half bright/washed, other half in hard shadow,
    # split by a diagonal shadow edge (like sun through a window).
    bright = ImageEnhance.Brightness(im).enhance(1.35)
    bright = ImageEnhance.Contrast(bright).enhance(1.05)
    dark = ImageEnhance.Brightness(im).enhance(0.42)
    mask = Image.new("L", im.size, 0)
    md = ImageDraw.Draw(mask)
    w, h = im.size
    md.polygon([(0, 0), (w * 0.62, 0), (w * 0.30, h), (0, h)], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(6))  # hard edge, slightly soft
    return Image.composite(bright, dark, mask)


def _blinding(center_y_frac: float):
    def apply(im: Image.Image) -> Image.Image:
        # Direct flash/sun straight into the lens: huge blown-white hotspot.
        overlay = Image.new("RGB", im.size, (255, 255, 255))
        mask = Image.new("L", im.size, 0)
        md = ImageDraw.Draw(mask)
        cx, cy = im.width * 0.5, im.height * center_y_frac
        md.ellipse([cx - im.width * 0.55, cy - im.height * 0.34,
                    cx + im.width * 0.55, cy + im.height * 0.34], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(70))
        out = Image.composite(overlay, im, mask)
        # Hot core: near-total whiteout in the very center.
        core = Image.new("L", im.size, 0)
        cd = ImageDraw.Draw(core)
        cd.ellipse([cx - im.width * 0.28, cy - im.height * 0.16,
                    cx + im.width * 0.28, cy + im.height * 0.16], fill=255)
        core = core.filter(ImageFilter.GaussianBlur(25))
        return Image.composite(overlay, out, core)
    return apply


def t_shadow(im: Image.Image) -> Image.Image:
    dark = ImageEnhance.Brightness(im).enhance(0.35)
    mask = Image.new("L", im.size, 0)
    md = ImageDraw.Draw(mask)
    for x in range(im.width):
        alpha = int(200 * (x / im.width) ** 2)
        md.line([(x, 0), (x, im.height)], fill=alpha)
    return Image.composite(dark, im, mask)


def t_lowres(im: Image.Image) -> Image.Image:
    small = im.resize((int(im.width * 0.3), int(im.height * 0.3)), Image.Resampling.BILINEAR)
    return small.resize(im.size, Image.Resampling.BILINEAR)


def t_jpeg(im: Image.Image) -> Image.Image:
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=16)
    buf.seek(0)
    return Image.open(buf).convert("RGB").copy()


def t_color_balance(rf: float, gf: float, bf: float):
    def apply(im: Image.Image) -> Image.Image:
        channels = im.convert("RGB").split()
        scaled = []
        for ch, f in zip(channels, (rf, gf, bf)):
            scaled.append(ch.point(lambda p, f=f: max(0, min(255, int(p * f)))))
        return Image.merge("RGB", scaled)
    return apply


def t_faded(im: Image.Image) -> Image.Image:
    out = ImageEnhance.Color(im).enhance(0.35)
    out = ImageEnhance.Contrast(out).enhance(0.82)
    return ImageEnhance.Brightness(out).enhance(1.08)


def t_vivid(im: Image.Image) -> Image.Image:
    out = ImageEnhance.Color(im).enhance(1.9)
    return ImageEnhance.Contrast(out).enhance(1.15)


def t_grayscale(im: Image.Image) -> Image.Image:
    return im.convert("L").convert("RGB")


def t_sepia(im: Image.Image) -> Image.Image:
    gray = im.convert("L")
    return Image.merge("RGB", (
        gray.point(lambda p: int(p * 1.07)),
        gray.point(lambda p: int(p * 0.88)),
        gray.point(lambda p: int(p * 0.62)),
    ))


def t_noise(im: Image.Image) -> Image.Image:
    noise = Image.frombytes("RGB", im.size, os.urandom(im.width * im.height * 3))
    return Image.blend(im, noise, 0.16)


def t_rotate(deg):
    return lambda im: im.rotate(deg, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=BG)


def t_perspective(im: Image.Image) -> Image.Image:
    w, h = im.size
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    dst = [(120, 190), (w - 50, 60), (w - 190, h - 130), (35, h - 230)]
    coeffs = _perspective_coeffs(dst, src)
    return im.transform((w, h), Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC)


def t_crop_top(im: Image.Image) -> Image.Image:
    return im.crop((0, int(im.height * 0.45), im.width, im.height))


def t_crop_right(im: Image.Image) -> Image.Image:
    return im.crop((0, 0, int(im.width * 0.78), im.height))


def t_crop_bottom(im: Image.Image) -> Image.Image:
    return im.crop((0, 0, im.width, int(im.height * 0.62)))


def _receipt(im: Image.Image, box) -> Image.Image:
    out = im.copy()
    d = ImageDraw.Draw(out)
    d.rectangle(box, fill=(238, 230, 205), outline=(150, 140, 110), width=3)
    x0, y0, x1, _y1 = box
    d.text((x0 + 24, y0 + 18), "PAYMENT RECEIPT", font=font(True, 26), fill=(90, 80, 60))
    d.text((x0 + 24, y0 + 58), "PHP 16,330.00", font=font(False, 26), fill=(90, 80, 60))
    d.ellipse([x0 + 8, y0 - 8, x0 + 32, y0 + 16], outline=(120, 120, 120), width=4)  # staple-ish
    return out


def t_receipt_logo(im: Image.Image) -> Image.Image:
    return _receipt(im, [35, 35, 430, 215])


def t_receipt_fields(im: Image.Image) -> Image.Image:
    return _receipt(im, [35, 225, 1010, 505])


def t_receipt_unflipped_third(im: Image.Image) -> Image.Image:
    # Receipt left flat: stapled at the top-left logo, covering ~1/3 of the page.
    return _receipt(im, [0, 0, int(W * 0.64), int(H * 0.52)])


def t_receipt_unflipped_half(im: Image.Image) -> Image.Image:
    # Receipt left flat covering ~1/2 of the page.
    return _receipt(im, [0, 0, int(W * 0.75), int(H * 0.66)])


def t_receipt_flipped_back(im: Image.Image) -> Image.Image:
    # Correct handling: receipt folded/flipped behind the SAI page; only a
    # beige flap peeks out around the top-left edges on the table.
    canvas = Image.new("RGB", (W + 320, H + 320), (150, 148, 140))
    d = ImageDraw.Draw(canvas)
    d.rectangle([50, 30, 1250, 1450], fill=(238, 230, 205), outline=(150, 140, 110), width=4)
    d.text((90, 80), "PAYMENT RECEIPT", font=font(True, 34), fill=(90, 80, 60))
    d.text((90, 140), "PHP 16,330.00", font=font(False, 32), fill=(90, 80, 60))
    canvas.paste(im, (250, 170))
    return canvas


def t_receipt_flipped_up(im: Image.Image) -> Image.Image:
    # Receipt flipped upward over the top edge: cover only the logo/header
    # strip; the identity fields below stay visible.
    return _receipt(im, [0, 0, int(W * 0.48), 205])


def t_moire(im: Image.Image) -> Image.Image:
    small = im.resize((im.width // 2, im.height // 2), Image.Resampling.NEAREST)
    up = small.resize(im.size, Image.Resampling.NEAREST)
    d = ImageDraw.Draw(up)
    for y in range(0, im.height, 5):
        d.line([(0, y), (im.width, y)], fill=(120, 130, 128), width=1)
    return up


def t_vignette(im: Image.Image) -> Image.Image:
    dark = ImageEnhance.Brightness(im).enhance(0.4)
    mask = Image.new("L", im.size, 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([-im.width * 0.25, -im.height * 0.25, im.width * 1.25, im.height * 1.25], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(180))
    return Image.composite(im, dark, mask)


def t_stretch(im: Image.Image) -> Image.Image:
    return im.resize((int(im.width * 0.72), im.height), Image.Resampling.BICUBIC)


def t_rot180(im: Image.Image) -> Image.Image:
    return im.rotate(180)


def t_rot90(im: Image.Image) -> Image.Image:
    return im.rotate(90, expand=True)


DIRTY_SPECS: list[tuple[str, int, object, str]] = [
    # (transform name, repetitions, function, expected route hint)
    ("clean", 3, lambda im: im, "standard"),
    ("mild_blur", 2, t_blur(1.6), "standard|assisted"),
    ("blur_r3", 2, t_blur(3), "assisted"),
    ("strong_blur", 2, t_blur(6), "assisted"),
    ("dark", 2, t_bright(0.45), "assisted"),
    ("very_dark", 1, t_bright(0.25), "assisted"),
    ("glare", 2, t_glare, "assisted"),
    ("blinding_glare", 1, _blinding(0.45), "assisted"),
    ("blinding_glare_top", 1, _blinding(0.16), "assisted|unusable"),
    ("half_shadow_sun", 2, t_half_shadow_sun, "assisted"),
    ("shadow", 1, t_shadow, "assisted"),
    ("lowres", 2, t_lowres, "assisted"),
    ("jpeg_low", 2, t_jpeg, "assisted"),
    ("noise", 1, t_noise, "assisted"),
    ("warm_cast", 1, t_color_balance(1.28, 1.05, 0.70), "assisted"),
    ("cool_cast", 1, t_color_balance(0.76, 0.92, 1.30), "assisted"),
    ("green_cast", 1, t_color_balance(0.80, 1.28, 0.88), "assisted"),
    ("magenta_cast", 1, t_color_balance(1.24, 0.82, 1.20), "assisted"),
    ("faded", 1, t_faded, "assisted"),
    ("vivid", 1, t_vivid, "assisted"),
    ("grayscale", 2, t_grayscale, "standard|assisted"),
    ("sepia", 1, t_sepia, "assisted"),
    ("rot_m5", 1, t_rotate(-5), "assisted"),
    ("rot_p8", 1, t_rotate(8), "assisted"),
    ("rot_m12", 1, t_rotate(-12), "assisted"),
    ("perspective", 2, t_perspective, "assisted"),
    ("rot180", 2, t_rot180, "assisted"),
    ("rot90", 1, t_rot90, "assisted"),
    ("crop_right", 1, t_crop_right, "assisted"),
    ("crop_bottom", 1, t_crop_bottom, "standard|assisted"),
    ("screen_moire", 1, t_moire, "assisted"),
    ("vignette", 1, t_vignette, "assisted"),
    ("stretch", 1, t_stretch, "assisted"),
    ("receipt_logo", 1, t_receipt_logo, "standard|assisted"),
    ("receipt_fields", 1, t_receipt_fields, "assisted"),
    ("receipt_unflipped_third", 2, t_receipt_unflipped_third, "unusable"),
    ("receipt_unflipped_half", 1, t_receipt_unflipped_half, "unusable"),
    ("receipt_flipped_back", 2, t_receipt_flipped_back, "standard|assisted"),
    ("receipt_flipped_up", 1, t_receipt_flipped_up, "standard|assisted"),
    ("cropped_top", 2, t_crop_top, "unusable"),
]


# --- wrong documents ---------------------------------------------------------

def _blank_page(i: int) -> Image.Image:
    return Image.new("RGB", (1400, 1800), (238, 238, 230))


def _school_id(i: int) -> Image.Image:
    img = Image.new("RGB", (1500, 900), (220, 225, 235))
    d = ImageDraw.Draw(img)
    d.rectangle([60, 60, 1440, 840], fill=(245, 247, 250), outline=(40, 70, 110), width=6)
    d.rectangle([90, 220, 430, 620], fill=(170, 185, 205))
    d.text((120, 380), "PHOTO", font=font(True, 44), fill=(60, 80, 105))
    d.text((500, 150), "SAMPLE SCHOOL", font=font(True, 48), fill=INK)
    d.text((500, 230), "STUDENT ID CARD", font=font(True, 40), fill=INK)
    d.text((500, 340), "NAME: SAMPLE STUDENT", font=font(False, 40), fill=INK)
    d.text((500, 420), "ID NO: 0000000000", font=font(False, 40), fill=INK)
    for x in range(500, 1300, 18):
        d.line([(x, 640), (x, 740)], fill=INK, width=6)
    return img


def _receipt_doc(i: int) -> Image.Image:
    img = Image.new("RGB", (900, 1600), (210, 210, 205))
    d = ImageDraw.Draw(img)
    d.rectangle([220, 80, 680, 1520], fill=(250, 250, 245), outline=(160, 160, 150), width=3)
    d.text((270, 140), "SAMPLE STORE", font=font(True, 36), fill=INK)
    for j in range(10):
        y = 240 + j * 60
        d.text((270, y), f"ITEM {j + 1} ......... {(j + 1) * 37}.00", font=font(False, 28), fill=INK)
    d.text((270, 900), "TOTAL  PHP 2,035.00", font=font(True, 32), fill=INK)
    d.text((270, 980), "THANK YOU", font=font(False, 28), fill=INK)
    return img


def _portal_screenshot(i: int) -> Image.Image:
    img = Image.new("RGB", (1100, 1800), (24, 28, 38))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 1100, 120], fill=(35, 42, 58))
    d.text((40, 35), "Student Portal", font=font(True, 44), fill=(235, 240, 250))
    d.text((40, 160), "Dashboard", font=font(True, 40), fill=(235, 240, 250))
    for j, label in enumerate(["My Grades", "Schedule", "Payments", "Announcements", "Messages"]):
        y = 280 + j * 130
        d.rounded_rectangle([40, y, 1060, y + 95], radius=18, fill=(48, 56, 74))
        d.text((80, y + 28), label, font=font(False, 38), fill=(220, 228, 245))
    return img


def _class_schedule(i: int) -> Image.Image:
    img = Image.new("RGB", (1700, 1200), (250, 250, 248))
    d = ImageDraw.Draw(img)
    d.text((60, 50), "CLASS SCHEDULE - SAMPLE", font=font(True, 44), fill=INK)
    rows = ["MON  07:00-10:00  MATH 101", "TUE  08:00-11:00  ENG 101", "WED  09:00-12:00  SCI 101", "THU  13:00-16:00  HIST 101"]
    for j, r in enumerate(rows):
        y = 160 + j * 80
        d.rectangle([60, y, 1640, y + 62], outline=(120, 130, 140), width=3)
        d.text((90, y + 14), r, font=font(False, 38), fill=INK)
    return img


def _handwritten_note(i: int) -> Image.Image:
    img = Image.new("RGB", (1500, 1100), (252, 252, 240))
    d = ImageDraw.Draw(img)
    for y in range(160, 1000, 90):
        d.line([(60, y), (1440, y)], fill=(170, 190, 220), width=3)
    notes = ["Please excuse SAMPLE STUDENT", "for being absent yesterday.", "Thank you!", "- Parent"]
    for j, line in enumerate(notes):
        d.text((90, 90 + j * 90), line, font=font(False, 46), fill=(40, 50, 120))
    return img


def _enrollment_form(i: int) -> Image.Image:
    img = Image.new("RGB", (1500, 1900), (250, 250, 246))
    d = ImageDraw.Draw(img)
    d.text((60, 60), "ENROLLMENT FORM", font=font(True, 52), fill=INK)
    fields = ["Full Name:", "Age:", "Address:", "Guardian:", "Contact Number:", "School Last Attended:"]
    for j, f in enumerate(fields):
        y = 220 + j * 110
        d.text((60, y), f, font=font(True, 40), fill=INK)
        d.line([(420, y + 45), (1400, y + 45)], fill=INK, width=3)
    return img


def _library_card(i: int) -> Image.Image:
    img = Image.new("RGB", (1300, 800), (226, 232, 240))
    d = ImageDraw.Draw(img)
    d.rectangle([60, 60, 1240, 740], fill=(250, 250, 245), outline=(80, 100, 130), width=5)
    d.text((100, 110), "CITY LIBRARY", font=font(True, 48), fill=INK)
    d.text((100, 200), "MEMBER CARD", font=font(False, 40), fill=INK)
    d.text((100, 320), "SAMPLE MEMBER", font=font(False, 42), fill=INK)
    for x in range(100, 900, 16):
        d.line([(x, 520), (x, 620)], fill=INK, width=5)
    return img


def _social_post(i: int) -> Image.Image:
    img = Image.new("RGB", (1100, 1200), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([80, 80, 1020, 1120], outline=(190, 195, 205), width=4)
    d.ellipse([120, 120, 230, 230], fill=(150, 170, 200))
    d.text((260, 150), "sample.user", font=font(True, 38), fill=INK)
    d.rectangle([120, 270, 980, 800], fill=(205, 220, 235))
    d.text((140, 850), "Great day! #campuslife", font=font(False, 36), fill=INK)
    d.text((140, 950), "Like   Comment   Share", font=font(False, 32), fill=(90, 100, 115))
    return img


WRONG_SPECS: list[tuple[str, int, object]] = [
    ("school_id", 2, _school_id),
    ("receipt", 2, _receipt_doc),
    ("portal_screenshot", 2, _portal_screenshot),
    ("blank_page", 1, _blank_page),
    ("class_schedule", 2, _class_schedule),
    ("handwritten_note", 1, _handwritten_note),
    ("enrollment_form", 1, _enrollment_form),
    ("library_card", 1, _library_card),
    ("social_post", 1, _social_post),
    ("food_receipt", 1, lambda i: _receipt_doc(i)),
]


def make_contact_sheet(cases: list[dict], out_path: Path, cols: int = 5, thumb_w: int = 360) -> None:
    rows = (len(cases) + cols - 1) // cols
    label_h = 34
    thumbs = []
    for case in cases:
        im = Image.open(case["_path"]).convert("RGB")
        ratio = thumb_w / im.width
        thumbs.append(im.resize((thumb_w, int(im.height * ratio))))
    thumb_h = max(t.height for t in thumbs) if thumbs else 0
    sheet = Image.new("RGB", (cols * (thumb_w + 12) + 12, rows * (thumb_h + label_h + 12) + 12), (245, 245, 245))
    d = ImageDraw.Draw(sheet)
    for idx, (case, thumb) in enumerate(zip(cases, thumbs)):
        x = 12 + (idx % cols) * (thumb_w + 12)
        y = 12 + (idx // cols) * (thumb_h + label_h + 12)
        sheet.paste(thumb, (x, y))
        d.text((x + 4, y + thumb.height + 6), case["case_id"], font=font(False, 22), fill=(20, 20, 20))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=88)


def prune_existing(out: Path) -> None:
    """Drop manifest entries whose files were deleted (e.g. cases a human
    judged totally wrong/unrealistic), rewrite manifest + contact sheets."""
    manifest_path = out / "manifest.json"
    cases = json.loads(manifest_path.read_text(encoding="utf-8"))
    kept, removed = [], []
    for case in cases:
        path = out / case["file"]
        if path.exists():
            kept.append({**case, "_path": path})
        else:
            removed.append(case["case_id"])
    dirty = [c for c in kept if c["category"] == "dirty_sai"]
    wrong = [c for c in kept if c["category"] == "wrong_document"]
    if dirty:
        make_contact_sheet(dirty, out / "dirty_contact.jpg", cols=5)
    if wrong:
        make_contact_sheet(wrong, out / "wrong_contact.jpg", cols=4, thumb_w=420)
    manifest = [{k: v for k, v in c.items() if not k.startswith("_")} for c in kept]
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"pruned {len(removed)} deleted case(s): {removed}")
    print(f"kept {len(kept)} case(s) (dirty={len(dirty)}, wrong={len(wrong)})")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="test-data/synthetic")
    parser.add_argument("--prune", action="store_true",
                        help="drop manifest entries whose files were deleted; resync sheets")
    args = parser.parse_args()
    out = Path(args.out)
    if args.prune:
        prune_existing(out)
        return
    dirty_dir = out / "dirty"
    wrong_dir = out / "wrong"
    dirty_dir.mkdir(parents=True, exist_ok=True)
    wrong_dir.mkdir(parents=True, exist_ok=True)

    total_dirty = sum(n for _, n, _, _ in DIRTY_SPECS)
    identities = make_identities(total_dirty + 5)
    cases: list[dict] = []
    ident_iter = iter(identities)
    seq = 0
    for transform_name, reps, fn, expected in DIRTY_SPECS:
        for rep in range(reps):
            seq += 1
            ident = next(ident_iter)
            case_id = f"dirty_{seq:03d}_{transform_name}"
            img = fn(make_sai(ident))
            path = dirty_dir / f"{case_id}.jpg"
            img.save(path, quality=92)
            cases.append({
                "case_id": case_id,
                "file": str(path.relative_to(out)).replace("\\", "/"),
                "category": "dirty_sai",
                "transform": transform_name,
                "expected_route": expected,
                "identity": {k: ident[k] for k in
                             ("student_name", "student_number", "school_email", "program", "school_year_term", "branch")},
                "_path": path,
            })

    wseq = 0
    for doc_name, reps, fn in WRONG_SPECS:
        for rep in range(reps):
            wseq += 1
            case_id = f"wrong_{wseq:03d}_{doc_name}"
            path = wrong_dir / f"{case_id}.jpg"
            fn(wseq).save(path, quality=92)
            cases.append({
                "case_id": case_id,
                "file": str(path.relative_to(out)).replace("\\", "/"),
                "category": "wrong_document",
                "transform": doc_name,
                "expected_route": "unusable",
                "identity": None,
                "_path": path,
            })

    make_contact_sheet([c for c in cases if c["category"] == "dirty_sai"], out / "dirty_contact.jpg", cols=5)
    make_contact_sheet([c for c in cases if c["category"] == "wrong_document"], out / "wrong_contact.jpg", cols=4, thumb_w=420)

    manifest = [{k: v for k, v in c.items() if not k.startswith("_")} for c in cases]
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"generated {len(cases)} cases -> {out}")
    print(f"  dirty SAI: {sum(1 for c in cases if c['category'] == 'dirty_sai')}")
    print(f"  wrong docs: {sum(1 for c in cases if c['category'] == 'wrong_document')}")
    print(f"  manifest: {out / 'manifest.json'}")


if __name__ == "__main__":
    main()
