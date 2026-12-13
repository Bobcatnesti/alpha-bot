from alpha_bot.ocr.validate import (
    branch_allowed,
    email_number_crosscheck,
    is_email_valid,
    is_name_valid,
    is_program_valid,
    is_student_number_valid,
    is_term_valid,
    validate_fields,
)

WHITELIST = ["sti.edu.ph"]


def test_student_number():
    assert is_student_number_valid("02000123456")
    assert is_student_number_valid("02000 123-456")
    assert not is_student_number_valid("02000ABC456")
    assert not is_student_number_valid("")


def test_email_whitelist_suffix():
    assert is_email_valid("DELACRUZ.123456@ORTIGAS-CAINTA.STI.EDU.PH", WHITELIST)
    assert is_email_valid("a.b@sti.edu.ph", WHITELIST)
    assert not is_email_valid("a.b@gmail.com", WHITELIST)
    assert not is_email_valid("not-an-email", WHITELIST)


def test_crosscheck_suffix_contained():
    # Sample pattern: email embeds part (suffix) of the student number.
    assert email_number_crosscheck("delacruz.123456@x.sti.edu.ph", "02000123456") is True
    assert email_number_crosscheck("delacruz.999999@x.sti.edu.ph", "02000123456") is False
    assert email_number_crosscheck("delacruz@x.sti.edu.ph", "02000123456") is None


def test_name_program_term():
    assert is_name_valid("DELA CRUZ, JUAN D.")
    assert not is_name_valid("JUAN")
    assert is_program_valid("BSIT, 1st Year")
    assert is_term_valid("2025-2026, 1st Term")
    assert not is_term_valid("First Term")


def test_branch_allowed():
    assert branch_allowed("Ortigas-Cainta", [])
    assert branch_allowed("STI College Ortigas-Cainta", ["ortigas-cainta"])
    assert not branch_allowed("STI College Cubao", ["ortigas-cainta"])


def test_validate_fields():
    result = validate_fields(
        {
            "student_name": "DELA CRUZ, JUAN D.",
            "student_number": "02000123456",
            "school_email": "delacruz.123456@ortigas-cainta.sti.edu.ph",
            "program": "BSIT, 1st Year",
            "school_year_term": "2025-2026, 1st Term",
        },
        WHITELIST,
    )
    assert result.required_ok
    assert result.crosscheck is True
