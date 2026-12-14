"""Image-quality metrics + 🟢/🟡/🔴 routing for uploaded SAI photos.

Routing contract (dirty phone photos are the expected input, not edge cases):
- standard  -> normal admin review (clean OCR fast-path)
- assisted  -> admin-assisted review (human reads/corrects; the default home
               for blurry/dark/garbled-but-genuine SAI photos)
- unusable  -> bot bounces only a wrong document or a readable photo whose
               identity band is genuinely absent/croped off (no admin post)
The classification only decides the queue; a human still makes every decision.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field

from PIL import Image, ImageFilter, ImageStat

from .validate import REQUIRED_FIELDS, ValidationResult

# --- tunable thresholds (calibrate with real samples in Milestone 2) ---
MIN_LABELS_STANDARD = 5
MIN_LABELS_ASSISTED = 4
SHARPNESS_BLUR_MAX = 2.0        # FIND_EDGES mean below this ~ unreadably blurry
BRIGHTNESS_MIN = 45.0
BRIGHTNESS_MAX = 222.0
CLIPPED_PCT_MAX = 40.0          # % pixels crushed to black or blown to white
LEFT_COLUMN_CUTOFF = 0.54       # right-hand label column starts ~here

FEEDBACK: dict[str, str] = {
    "WRONG_DOCUMENT": (
        "This doesn't look like a Student Assessment Invoice. Please upload a photo "
        "of the invoice paper showing the Student Name, Student Number, and MS Office "
        "email lines at the top — not an ID card, receipt, or app screenshot."
    ),
    "CROPPED_TOP": (
        "The top of the page is cut off. Include the STI header and the Student Name, "
        "Student Number, and MS Office lines in the photo."
    ),
    "MISSING_TOP_FIELDS": (
        "I couldn't find the name / student number / email lines. Please make sure "
        "the top section of the invoice is fully visible."
    ),
    "BLURRY": (
        "The photo is blurry. Move closer, tap the text to focus, keep the paper "
        "flat, and avoid holding the camera too far away."
    ),
    "TOO_DARK": "The photo is too dark. Take it in brighter, even light and avoid shadows.",
    "GLARE": "Part of the photo is washed out by glare. Tilt the paper slightly and avoid direct light/flash.",
    "RECEIPT_COVERING": (
        "The stapled payment receipt covers the top fields (it's stapled at the "
        "STI logo, top-left, and covers a third to half of the page when flat). "
        "Flip/fold it over behind the invoice page — don't remove the staple — "
        "so the Student Name, Number, and MS Office lines are fully visible."
    ),
    "UNREADABLE": (
        "I couldn't read that photo well enough. Please retake it following the "
        "guide below — flat paper, full top section, even light, aligned corners."
    ),
}


@dataclass
class QualityMetrics:
    width: int = 0
    height: int = 0
    mean_brightness: float = 0.0
    highlight_pct: float = 0.0
    shadow_pct: float = 0.0
    sharpness: float = 0.0
    # % of the top-left quadrant covered by light non-cyan paper (the stapled
    # payment receipt, which sits over the logo corner until flipped behind).
    top_left_receipt_pct: float = 0.0

    @property
    def severe_blur(self) -> bool:
        return self.sharpness < SHARPNESS_BLUR_MAX

    @property
    def severe_dark(self) -> bool:
        return self.mean_brightness < BRIGHTNESS_MIN

    @property
    def severe_glare(self) -> bool:
        return (
            self.mean_brightness > BRIGHTNESS_MAX
            or max(self.highlight_pct, self.shadow_pct) > CLIPPED_PCT_MAX
        )

    @property
    def severe_quality_issue(self) -> bool:
        return self.severe_blur or self.severe_dark or self.severe_glare


def measure_quality(image: Image.Image) -> QualityMetrics:
    gray = image.convert("L")
    # Downscale for stable metric scales across resolutions.
    small = gray.copy()
    small.thumbnail((900, 900))
    hist = small.histogram()
    total = max(1, small.width * small.height)
    shadow_pct = sum(hist[:11]) / total * 100
    highlight_pct = sum(hist[245:]) / total * 100
    edges = small.filter(ImageFilter.FIND_EDGES)
    sharpness = ImageStat.Stat(edges).mean[0]
    # Receipt occlusion: light pixels in the top-left quadrant that are NOT
    # the cyan SAI paper tint (receipt paper is white/beige: R-B near/above 0,
    # vs cyan paper R-B << 0). Dark logo/text pixels are excluded by brightness.
    rgb_small = image.convert("RGB")
    rgb_small.thumbnail((900, 900))
    quad_w, quad_h = int(rgb_small.width * 0.45), int(rgb_small.height * 0.55)
    quad = rgb_small.crop((0, 0, quad_w, quad_h)).resize((90, 110))
    receipt_px = sum(
        1 for r, g, b in quad.getdata() if (r - b) > -5 and (r + g + b) // 3 > 90
    )
    receipt_pct = receipt_px / max(1, quad.width * quad.height) * 100
    return QualityMetrics(
        width=image.width,
        height=image.height,
        mean_brightness=ImageStat.Stat(gray).mean[0],
        highlight_pct=highlight_pct,
        shadow_pct=shadow_pct,
        sharpness=sharpness,
        top_left_receipt_pct=receipt_pct,
    )


@dataclass
class RouteDecision:
    route: str  # standard | assisted | unusable
    reasons: list[str] = dc_field(default_factory=list)          # machine codes
    feedback_codes: list[str] = dc_field(default_factory=list)   # student-facing

    @property
    def feedback(self) -> list[str]:
        return [FEEDBACK[c] for c in self.feedback_codes if c in FEEDBACK]


def _quality_feedback(metrics: QualityMetrics) -> str | None:
    if metrics.severe_blur:
        return "BLURRY"
    if metrics.severe_dark:
        return "TOO_DARK"
    if metrics.severe_glare:
        return "GLARE"
    return None


def classify(
    labels_found: set[str],
    validation: ValidationResult,
    confidences: dict[str, float],
    metrics: QualityMetrics,
    min_confidence: float = 70.0,
    has_branch: bool = False,
) -> RouteDecision:
    """Route a photo.

    Dirty phone photos are the expected input: students upload whatever their
    camera produced — often blurry, dark, or skewed — and a human admin can
    usually still read it. So quality problems alone never bounce a photo;
    they route it to the admin-assisted queue. The bot only bounces (🔴) a
    wrong document, or a readable photo whose identity band is genuinely
    absent. 🟢 standard is a convenience fast-path, not a bar.
    """
    label_count = len(labels_found)
    missing_top = [f for f in REQUIRED_FIELDS if f not in labels_found]
    q_code = _quality_feedback(metrics)
    identity = {"student_name", "student_number", "school_email"} & labels_found
    structure = {"program", "school_year_term", "date"} & labels_found
    # A recovered branch header is itself SAI-structure evidence (blurry
    # photos may lose every label but keep the college name readable).
    sai_like = bool(identity) or len(structure) >= 2 or label_count >= 3 or has_branch

    # 🔴 Wrong document: no SAI structure at all (blank/black = unreadable).
    if not sai_like:
        if metrics.top_left_receipt_pct >= 30:
            return RouteDecision("unusable", ["receipt_covering"], ["RECEIPT_COVERING"])
        if label_count == 0 and metrics.severe_dark:
            return RouteDecision("unusable", ["too_dark_no_labels"], ["TOO_DARK"])
        if label_count == 0 and metrics.severe_glare:
            return RouteDecision("unusable", ["glare_no_labels"], ["GLARE"])
        return RouteDecision("unusable", ["document_score_low"], ["WRONG_DOCUMENT"])

    # Identity band absent from OCR labels: in a readable photo it was
    # genuinely cropped off -> bounce. In a dirty photo OCR may simply have
    # slightly missed those labels -> let a human look at the image.
    if not identity:
        # Stapled receipt laid flat over the identity band (top-left occlusion):
        # a human can't read covered fields either — bounce with flip guidance.
        if metrics.top_left_receipt_pct >= 30:
            return RouteDecision("unusable", ["receipt_covering"], ["RECEIPT_COVERING"])
        # Branch header recovered (or severe quality): the SAI top is present
        # but OCR missed the identity labels — a human can read the image.
        if has_branch or metrics.severe_quality_issue:
            reasons = [f"missing:{','.join(missing_top)}"]
            if q_code:
                reasons.append(f"quality:{q_code}")
            return RouteDecision("assisted", reasons, [])
        code = "CROPPED_TOP" if structure else "MISSING_TOP_FIELDS"
        return RouteDecision("unusable", [f"missing:{','.join(missing_top)}"], [code])

    # SAI-like with (part of) the identity band visible to OCR — dirty or
    # not, a human can take it from here.

    required_conf = [confidences.get(f, 0.0) for f in REQUIRED_FIELDS]
    low_confidence = bool(required_conf) and min(required_conf) < min_confidence

    # 🟢 Standard: enough labels, all required fields valid, confident, readable.
    if (
        label_count >= MIN_LABELS_STANDARD
        and validation.required_ok
        and not low_confidence
        and not metrics.severe_quality_issue
        and metrics.top_left_receipt_pct < 30
        and validation.crosscheck is not False
    ):
        return RouteDecision("standard", [], [])

    # 🟡 Everything else SAI-like goes to a human with best-effort fields.
    # Dirty/garbled/low-confidence is expected from phone photos — the admin
    # reads the image and corrects fields instead of bouncing the student.
    reasons = []
    if missing_top:
        reasons.append(f"missing:{','.join(missing_top)}")
    if label_count < MIN_LABELS_STANDARD:
        reasons.append("few_labels")
    if not validation.required_ok:
        bad = [f for f in REQUIRED_FIELDS if not validation.validity.get(f)]
        reasons.append(f"invalid:{','.join(bad)}")
    if low_confidence:
        reasons.append("low_confidence")
    if validation.crosscheck is False:
        reasons.append("email_number_mismatch")
    if q_code:
        reasons.append(f"quality:{q_code}")
    if metrics.top_left_receipt_pct >= 30:
        reasons.append("quality:RECEIPT_COVERING")
    return RouteDecision("assisted", reasons, [])
