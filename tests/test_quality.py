"""🟢/🟡/🔴 routing for standard, borderline, and unusable photos."""

from alpha_bot.ocr.quality import QualityMetrics, classify
from alpha_bot.ocr.validate import validate_fields

WHITELIST = ["sti.edu.ph"]
GOOD_FIELDS = {
    "student_name": "DELA CRUZ, JUAN D.",
    "student_number": "02000123456",
    "school_email": "delacruz.123456@ortigas-cainta.sti.edu.ph",
    "program": "BSIT, 1st Year",
    "school_year_term": "2025-2026, 1st Term",
}
ALL_LABELS = {"student_name", "student_number", "school_email", "program", "school_year_term", "date"}
CONF = {k: 92.0 for k in GOOD_FIELDS}


def good_metrics():
    return QualityMetrics(width=2000, height=2800, mean_brightness=180,
                          highlight_pct=1, shadow_pct=1, sharpness=14.0)


def route(fields, labels, metrics, conf=None):
    validation = validate_fields(fields, WHITELIST)
    decision = classify(labels, validation, conf or CONF, metrics)
    return decision


def test_standard_photo():
    decision = route(GOOD_FIELDS, ALL_LABELS, good_metrics())
    assert decision.route == "standard"


def test_wrong_document():
    metrics = good_metrics()
    metrics.sharpness = 0.4  # also blurry, but document score decides first
    decision = route({}, {"date"}, metrics, conf={})
    assert decision.route == "unusable"
    assert "WRONG_DOCUMENT" in decision.feedback_codes


def test_cropped_top():
    fields = {"program": "BSIT, 1st Year", "school_year_term": "2025-2026, 1st Term"}
    decision = route(fields, {"program", "school_year_term", "date"}, good_metrics(), conf={})
    assert decision.route == "unusable"
    assert "CROPPED_TOP" in decision.feedback_codes


def test_blurry_but_extracted_goes_to_admin():
    metrics = good_metrics()
    metrics.sharpness = 0.5
    decision = route(GOOD_FIELDS, ALL_LABELS, metrics)
    assert decision.route == "assisted"
    assert any(r.startswith("quality:") for r in decision.reasons)


def test_branch_only_blurry_sai_goes_to_admin():
    # OCR lost every label to blur but recovered the college branch header:
    # that's SAI-structure evidence -> assisted, not wrong-document.
    metrics = good_metrics()
    metrics.sharpness = 0.5
    validation = validate_fields({}, WHITELIST)
    decision = classify(set(), validation, {}, metrics, has_branch=True)
    assert decision.route == "assisted"


def test_branch_only_readable_photo_goes_to_admin():
    # Sharpness above the "severe" threshold, labels lost, branch recovered:
    # header presence alone proves an SAI top section a human can read.
    metrics = good_metrics()
    validation = validate_fields({}, WHITELIST)
    decision = classify(set(), validation, {}, metrics, has_branch=True)
    assert decision.route == "assisted"


def test_dirty_sai_like_photo_goes_to_admin_not_bounced():
    # Dirty phone photos are expected: even with severe blur and thin OCR
    # recovery, an SAI-like photo routes to a human who can read the image.
    metrics = good_metrics()
    metrics.sharpness = 0.5
    fields = {"student_name": "DELA CRUZ JUAN"}
    decision = route(fields, {"student_name", "program"}, metrics, conf={"student_name": 30})
    assert decision.route == "assisted"
    assert any(r.startswith("quality:") for r in decision.reasons)


def test_wrong_email_domain_is_assisted_not_bounced():
    fields = dict(GOOD_FIELDS, school_email="delacruz.123456@gmail.com")
    decision = route(fields, ALL_LABELS, good_metrics())
    assert decision.route == "assisted"
    assert any("school_email" in r for r in decision.reasons)


def test_receipt_covering_identity_bounces_with_flip_guidance():
    # Receipt left flat over the top-left identity band: right-column labels
    # still read, identity labels gone, occlusion metric high -> 🔴 receipt.
    metrics = good_metrics()
    metrics.top_left_receipt_pct = 55.0
    fields = {"program": "BSIT, 1st Year", "school_year_term": "2025-2026, 1st Term"}
    decision = route(fields, {"program", "school_year_term", "date"}, metrics, conf={})
    assert decision.route == "unusable"
    assert "RECEIPT_COVERING" in decision.feedback_codes


def test_receipt_partial_cover_assisted_not_standard():
    metrics = good_metrics()
    metrics.top_left_receipt_pct = 55.0
    decision = route(GOOD_FIELDS, ALL_LABELS, metrics)
    assert decision.route == "assisted"
    assert "quality:RECEIPT_COVERING" in decision.reasons


def test_email_number_mismatch_flagged():
    fields = dict(GOOD_FIELDS, school_email="delacruz.999999@ortigas-cainta.sti.edu.ph")
    decision = route(fields, ALL_LABELS, good_metrics())
    assert decision.route == "assisted"
    assert "email_number_mismatch" in decision.reasons
