"""Field validators + soft cross-checks for extracted SAI values.

Validators never reject a student by themselves — results feed the 🟢/🟡/🔴
routing in quality.py and the admin's judgement in the review step.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field

STUDENT_NUMBER_RE = re.compile(r"^\d{9,12}$")
EMAIL_RE = re.compile(r"^[a-z][a-z0-9._-]*@([a-z0-9-]+\.)+[a-z]{2,}$")
TERM_RE = re.compile(r"\d{4}\s*[-–]\s*\d{4}")
PROGRAM_RE = re.compile(r"^[A-Z][A-Z0-9&/\- ]*")
YEARISH_RE = re.compile(r"(1st|2nd|3rd|4th|first|second|third|fourth|\d\s*(st|nd|rd|th)?\s*year)", re.I)

REQUIRED_FIELDS = ("student_name", "student_number", "school_email")


def normalize_student_number(raw: str) -> str:
    return re.sub(r"[\s-]", "", raw.strip())


def is_student_number_valid(raw: str) -> bool:
    return bool(STUDENT_NUMBER_RE.match(normalize_student_number(raw)))


def normalize_email(raw: str) -> str:
    return raw.strip().lower().strip(string.punctuation)


def email_domain(email: str) -> str:
    parts = normalize_email(email).split("@")
    return parts[1] if len(parts) == 2 else ""


def is_email_valid(raw: str, whitelist: list[str]) -> bool:
    email = normalize_email(raw)
    if not EMAIL_RE.match(email):
        return False
    domain = email_domain(email)
    return any(domain == allowed or domain.endswith("." + allowed) for allowed in whitelist)


def is_name_valid(raw: str) -> bool:
    tokens = [t for t in re.split(r"[\s,]+", raw.strip()) if t.strip(string.punctuation)]
    return len(tokens) >= 2 and all(any(ch.isalpha() for ch in t) for t in tokens)


def is_program_valid(raw: str) -> bool:
    return bool(PROGRAM_RE.match(raw.strip().upper())) and bool(YEARISH_RE.search(raw))


def is_term_valid(raw: str) -> bool:
    return bool(TERM_RE.search(raw))


def branch_allowed(branch: str, allowed_branches: list[str]) -> bool:
    if not allowed_branches:
        return True
    haystack = branch.lower()
    return any(name in haystack for name in allowed_branches)


def email_number_crosscheck(school_email: str, student_number: str) -> bool | None:
    """True if the email's numeric part appears in the student number.

    On the sample SAI the MS Office email embeds only part of the student
    number, so this is a *soft* signal: containment, not equality. None =
    no digits to compare.
    """
    local = normalize_email(school_email).split("@")[0]
    digits = re.sub(r"\D", "", local)
    number = normalize_student_number(student_number)
    if not digits or not number:
        return None
    return digits in number


@dataclass
class ValidationResult:
    validity: dict[str, bool] = field(default_factory=dict)
    crosscheck: bool | None = None

    @property
    def valid_required(self) -> list[str]:
        return [f for f in REQUIRED_FIELDS if self.validity.get(f)]

    @property
    def required_ok(self) -> bool:
        return len(self.valid_required) == len(REQUIRED_FIELDS)


def validate_fields(fields: dict[str, str], domain_whitelist: list[str]) -> ValidationResult:
    validity = {
        "student_name": is_name_valid(fields.get("student_name", "")),
        "student_number": is_student_number_valid(fields.get("student_number", "")),
        "school_email": is_email_valid(fields.get("school_email", ""), domain_whitelist),
        "program": is_program_valid(fields.get("program", "")),
        "school_year_term": is_term_valid(fields.get("school_year_term", "")),
    }
    crosscheck = email_number_crosscheck(
        fields.get("school_email", ""), fields.get("student_number", "")
    )
    return ValidationResult(validity=validity, crosscheck=crosscheck)
