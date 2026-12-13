"""Verification state machine."""

from __future__ import annotations

AWAITING_SAI = "awaiting_sai"
OCR_PROCESSING = "ocr_processing"
AWAITING_REVIEW = "awaiting_review"
APPROVED_AWAITING_CODE_TASK = "approved_awaiting_code_task"
AWAITING_CODE_REPLY = "awaiting_code_reply"
VERIFIED = "verified"
REJECTED = "rejected"
EXPIRED = "expired"
CANCELLED = "cancelled"

TERMINAL = {VERIFIED, REJECTED, EXPIRED, CANCELLED}
PENDING = {AWAITING_SAI, OCR_PROCESSING, AWAITING_REVIEW, APPROVED_AWAITING_CODE_TASK, AWAITING_CODE_REPLY}

# state -> set of states it may move to (enforced softly by callers via repo.transition)
TRANSITIONS: dict[str, set[str]] = {
    AWAITING_SAI: {OCR_PROCESSING, EXPIRED, CANCELLED},
    OCR_PROCESSING: {AWAITING_REVIEW, AWAITING_SAI, EXPIRED, CANCELLED},
    AWAITING_REVIEW: {APPROVED_AWAITING_CODE_TASK, REJECTED, AWAITING_SAI, EXPIRED, CANCELLED},
    APPROVED_AWAITING_CODE_TASK: {AWAITING_CODE_REPLY, APPROVED_AWAITING_CODE_TASK, CANCELLED, EXPIRED},
    AWAITING_CODE_REPLY: {VERIFIED, APPROVED_AWAITING_CODE_TASK, CANCELLED, EXPIRED},
    VERIFIED: set(),
    REJECTED: {AWAITING_SAI},  # student may re-upload after a rejection
    EXPIRED: set(),
    CANCELLED: set(),
}


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, set())
