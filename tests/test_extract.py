"""Label-anchored extraction over synthetic word boxes (no OCR binary needed)."""

from alpha_bot.ocr.extract import WordBox, extract_from_words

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


def test_empty_words():
    result = extract_from_words([], W, H)
    assert result.fields == {}
    assert result.labels_found == set()
