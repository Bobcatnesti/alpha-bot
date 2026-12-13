"""Image-quality metrics + 🟢/🟡/🔴 routing for uploaded SAI photos.

Routing contract:
- standard  -> normal admin review
- assisted  -> admin-assisted review (human reads/corrects; never auto-reject)
- unusable  -> bot bounces with specific retake guidance (no admin post)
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
        "Part of the top fields looks covered (stapled receipt?). Unfold or flatten "
        "it so the name, number, and email lines below the header are fully visible."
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
    return QualityMetrics(
        width=image.width,
        height=image.height,
        mean_brightness=ImageStat.Stat(gray).mean[0],
        highlight_pct=highlight_pct,
        shadow_pct=shadow_pct,
        sharpness=sharpness,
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
) -> RouteDecision:
    label_count = len(labels_found)
    missing_top = [f for f in REQUIRED_FIELDS if f not in labels_found]
    q_code = _quality_feedback(metrics)

    # 🔴 Wrong document: almost no SAI labels at all. (If a required label did
    # show up but quality is severe, the photo is an unreadable SAI instead.)
    if label_count <= 2:
        if q_code and ({"student_name", "student_number", "school_email"} & labels_found):
            return RouteDecision("unusable", [f"quality:{q_code}"], [q_code])
        return RouteDecision("unusable", ["document_score_low"], ["WRONG_DOCUMENT"])

    # 🔴 Top identity band cropped/missing (severe quality problems get
    # their own, more actionable feedback first).
    if missing_top:
        if metrics.severe_quality_issue and q_code and label_count <= 3:
            return RouteDecision("unusable", [f"quality:{q_code}"], [q_code])
        if label_count <= 3:
            code = "CROPPED_TOP" if ({"program", "school_year_term", "date"} & labels_found) else "MISSING_TOP_FIELDS"
            return RouteDecision("unusable", [f"missing:{','.join(missing_top)}"], [code])
        reasons = [f"missing:{','.join(missing_top)}"]
        return RouteDecision("assisted", reasons, [])

    required_conf = [confidences.get(f, 0.0) for f in REQUIRED_FIELDS]
    low_confidence = bool(required_conf) and min(required_conf) < min_confidence

    # 🟢 Standard: enough labels, all required fields valid, confident, readable.
    if (
        label_count >= MIN_LABELS_STANDARD
        and validation.required_ok
        and not low_confidence
        and not metrics.severe_quality_issue
        and validation.crosscheck is not False
    ):
        return RouteDecision("standard", [], [])

    # 🔴 Severe quality problem AND extraction didn't recover the data.
    if metrics.severe_quality_issue and not validation.required_ok and q_code:
        return RouteDecision("unusable", [f"quality:{q_code}"], [q_code])

    # 🟡 Everything else readable-ish goes to a human with best-effort fields.
    reasons: list[str] = []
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
    if label_count >= MIN_LABELS_ASSISTED or validation.valid_required:
        return RouteDecision("assisted", reasons, [])

    # 🔴 Too little recovered to be worth a human's queue slot: guided retake.
    feedback = q_code or "UNREADABLE"
    if missing_top:
        feedback = "MISSING_TOP_FIELDS"
    return RouteDecision("unusable", reasons or ["insufficient_data"], [feedback])
