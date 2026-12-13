"""Manual executor: the bot only creates the task; the admin does the sending."""

from __future__ import annotations

from .base import CodeTaskPayload, build_message


def manual_payload(task_id: str, recipient: str, code: str) -> CodeTaskPayload:
    return CodeTaskPayload(
        executor="manual",
        task_id=task_id,
        recipient=recipient,
        message=build_message(code, task_id),
    )
