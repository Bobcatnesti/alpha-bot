"""Label-anchored extraction over synthetic word boxes (no OCR binary needed)."""

from types import SimpleNamespace

from alpha_bot.ocr.extract import (
    WordBox,
    ExtractedSAI,
    _merge_candidates,
    _ocrs_words_from_json,
    _paddle_words_from_result,
    _parse_vlm_json,
    _vlm_fields_from_response,
    _snap_email_domain,
    extract_from_words,
)

W, H = 2600, 2800


def word(text, x, y, conf=92.0):
    return WordBox(text=text, x0=x, y0=y, x1=x + max(10, len(text) * 22), y1=y + 36, conf=conf)


def synthetic_words():
    words = []
    # Branch header line
    words.append(word("STI", 100, 120))
    words.append(word("COLLEGE", 220, 120))
    words.append(word("ORTIGAS-CAINTA", 420, 120))
    # Left column (labels ~x100, values ~x470) and right column (labels ~x1150, values ~x1500)
    rows = [
        (300, [("STUDENT", 100), ("NAME:", 320), ("DELA", 470), ("CRUZ,", 640), ("JUAN", 820), ("D.", 980)],
         [("PROGRAM", 1400), ("/", 1630), ("YEAR", 1670), ("LEVEL:", 1800), ("BSIT,", 2000), ("1st", 2140), ("Year", 2280)]),
        (380, [("STUDENT", 100), ("NUMBER:", 320), ("02000123456", 470)],
         [("SCHOOL", 1400), ("YEAR", 1580), ("AND", 1740), ("TERM:", 1850), ("2025-2026,", 2050), ("1st", 2260), ("Term", 2370)]),
        (460, [("MS", 100), ("OFFICE:", 190), ("DELACRUZ.123456@ORTIGAS-CAINTA.STI.EDU.PH", 470)], []),
    ]
    for y, left, right in rows:
        for text, x in left:
            words.append(word(text, x, y))
        for text, x in right:
            words.append(word(text, x, y))
    return words


def test_extracts_all_fields():
    result = extract_from_words(synthetic_words(), W, H)
    assert result.fields["student_name"] == "DELA CRUZ, JUAN D."
    assert result.fields["student_number"] == "02000123456"
    assert result.fields["school_email"] == "delacruz.123456@ortigas-cainta.sti.edu.ph"
    assert result.fields["program"] == "BSIT, 1st Year"
    assert result.fields["school_year_term"] == "2025-2026, 1st Term"
    assert result.fields["branch"] == "Ortigas-Cainta"
    assert result.labels_found == {
        "student_name", "student_number", "school_email", "program", "school_year_term"
    }
    assert result.confidences["student_number"] == 92.0


def test_left_values_stop_at_right_column():
    # A right-column label on the same line must not leak into the left value.
    result = extract_from_words(synthetic_words(), W, H)
    assert "BSIT" not in result.fields["student_name"]


def test_spaceless_rapidocr_tokens():
    # RapidOCR often drops spaces entirely: "STUDENTNAME:" / "DELACRUZ,JUAND."
    words = [
        word("STICOLLEGEORTIGAS-CAINTA", 100, 120),
        word("STUDENTNAME:", 200, 300), word("DELACRUZ,JUAND.", 432, 300),
        word("PROGRAM/YEARLEVEL:", 950, 300), word("BSIT,1stYear", 1231, 300),
        word("STUDENTNUMBER:", 199, 340), word("02100000011", 432, 340),
        word("SCHOOLYEARANDTERM:", 952, 340), word("2025-2026,1stTerm", 1230, 340),
        word("MSOFFICE:", 198, 380), word("DELACRUZ.000011@ORTIGAS-CAINTA.STI.EDU.PH", 432, 380),
        word("DATE:", 949, 380), word("NOV-01-2025", 1230, 380),
    ]
    result = extract_from_words(words, W, H)
    assert result.fields["student_number"] == "02100000011"
    assert result.fields["school_email"] == "delacruz.000011@ortigas-cainta.sti.edu.ph"
    assert result.fields["program"] == "BSIT,1stYear"
    assert result.fields["school_year_term"] == "2025-2026,1stTerm"
    assert result.fields["branch"] == "Ortigas-Cainta"
    assert {"student_name", "student_number", "school_email", "program", "school_year_term"} <= result.labels_found


def test_signature_caption_is_not_student_name():
    words = [
        word("STUDENT", 300, 2000), word("NAME", 520, 2000),
        word("AND", 700, 2000), word("SIGNATURE", 820, 2000),
    ]
    result = extract_from_words(words, W, H)
    assert "student_name" not in result.fields


def test_spaceless_signature_caption_is_not_student_name():
    # Rotated rescue variants can place the caption anywhere; the value guard
    # (not just the top-band rule) must reject it.
    words = [word("STUDENTNAMEANDSIGNATURE", 300, 200)]
    result = extract_from_words(words, W, H)
    assert "student_name" not in result.fields


def test_branch_only_from_top_band():
    words = [
        word("COLLEGE", 200, 1500), word("SOMETHINGELSE", 420, 1500),
        word("MORETEXT", 700, 1500), word("EVENMORE", 950, 1500),
    ]
    result = extract_from_words(words, W, H)
    assert "branch" not in result.fields


def test_ocrs_json_parsing():
    data = {
        "image_width": 1700, "image_height": 2200,
        "paragraphs": [{"lines": [{"text": "STUDENT NAME: DELA CRUZ", "words": [
            {"text": "STUDENT", "vertices": [[448, 137], [401, 137], [401, 114], [448, 114]]},
            {"text": "NAME:", "vertices": [[520, 138], [455, 138], [455, 115], [520, 115]]},
            {"text": "DELA", "vertices": [[620, 138], [530, 138], [530, 115], [620, 115]], "confidence": 0.87},
        ]}]}],
    }
    words = _ocrs_words_from_json(data)
    assert [w.text for w in words] == ["STUDENT", "NAME:", "DELA"]
    assert (words[0].x0, words[0].y0, words[0].x1, words[0].y1) == (401.0, 114.0, 448.0, 137.0)
    assert words[0].conf == 80.0  # ocrs emits no confidence -> neutral default
    assert words[2].conf == 87.0  # fractional confidence scaled to 0-100


def test_paddle_result_parsing():
    result = [[
        [[[100, 200], [300, 200], [300, 240], [100, 240]], ["STUDENT NAME:", 0.99]],
        [[[320, 200], [520, 200], [520, 240], [320, 240]], ["DELA CRUZ, JUAN D.", 0.87]],
    ]]
    words = _paddle_words_from_result(result)
    assert [w.text for w in words] == ["STUDENT NAME:", "DELA CRUZ, JUAN D."]
    assert (words[1].x0, words[1].y0, words[1].x1, words[1].y1) == (320.0, 200.0, 520.0, 240.0)
    assert words[1].conf == 87.0
    assert _paddle_words_from_result(None) == []
    assert _paddle_words_from_result([None]) == []


def test_vlm_response_parsing():
    data = {"choices": [{"message": {"content": (
        '```json\n{"student_name": "DELA CRUZ, JUAN D.", "student_number": "02100000011", '
        '"school_email": "delacruz.000011@ortigas-cainta.sti.edu.ph", "program": "BSIT, 1st Year", '
        '"school_year_term": "", "branch": "ORTIGAS-CAINTA", "unknown_field": "ignored"}\n```'
    )}}]}
    fields = _vlm_fields_from_response(data)
    assert fields["student_name"] == "DELA CRUZ, JUAN D."
    assert fields["branch"] == "ORTIGAS-CAINTA"
    assert "school_year_term" not in fields  # empty dropped
    assert "unknown_field" not in fields
    assert _parse_vlm_json("no json here") == {}
    assert _vlm_fields_from_response({}) == {}


def test_empty_words():
    result = extract_from_words([], W, H)
    assert result.fields == {}
    assert result.labels_found == set()


def test_student_number_confusable_correction():
    words = synthetic_words()
    # Corrupt the student-number token with common OCR digit confusions.
    for w in words:
        if w.text == "02000123456":
            w.text = "O2OOOI23456"
    result = extract_from_words(words, W, H)
    assert result.fields["student_number"] == "02000123456"


def test_email_domain_snap():
    cfg = SimpleNamespace(domain_whitelist=["sti.edu.ph"])
    assert _snap_email_domain("delacruz.123456@ortigas-cainta.sti.edu,ph", cfg) == (
        "delacruz.123456@ortigascainta.sti.edu.ph"
    )
    # A valid domain is untouched.
    assert _snap_email_domain("delacruz.123456@cubao.sti.edu.ph", cfg) == "delacruz.123456@cubao.sti.edu.ph"


def test_ensemble_merge_picks_valid_per_field():
    cfg = SimpleNamespace(domain_whitelist=["sti.edu.ph"])
    cand_a = ExtractedSAI(
        fields={
            "student_name": "DELA CRUZ, JUAN D.",
            "student_number": "02000123456",
            "school_email": "not-an-email",
            "branch": "Cubao",
        },
        confidences={"student_name": 95.0, "student_number": 90.0, "school_email": 40.0},
        labels_found={"student_name", "student_number", "school_email"},
        engine="tesseract", variant="base", score=50.0,
    )
    cand_b = ExtractedSAI(
        fields={
            "student_name": "DELA CRUZ, JUAN",
            "school_email": "delacruz.123456@cubao.sti.edu.ph",
            "branch": "Cubao",
        },
        confidences={"student_name": 60.0, "school_email": 97.0},
        labels_found={"student_name", "school_email"},
        engine="rapid", variant="equalize", score=60.0,
    )
    merged = _merge_candidates([cand_a, cand_b], cfg)
    # Valid email from B beats A's invalid one despite lower candidate score.
    assert merged.fields["school_email"] == "delacruz.123456@cubao.sti.edu.ph"
    # Higher-confidence valid name from A wins.
    assert merged.fields["student_name"] == "DELA CRUZ, JUAN D."
    assert merged.fields["student_number"] == "02000123456"
    assert merged.fields["branch"] == "Cubao"
    assert merged.labels_found == {"student_name", "student_number", "school_email"}
    assert merged.engine == "ensemble"
