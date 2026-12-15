"""Shared code-task payload + provider interface.

Executors differ, payload doesn't: {task_id, recipient, message, executor}.
- manual:    admin copies/pastes into Teams, presses Send, clicks Mark Sent.
- extension: browser extension fills Teams; admin presses Send; extension
             auto-clicks Mark Sent in the Discord tab.
- scrape:    bot's own Playwright browser does everything, unsupervised.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote


@dataclass
class CodeTaskPayload:
    executor: str  # manual | extension | scrape
    task_id: str
    recipient: str  # student's school email / Teams account identifier
    message: str    # full text to send via Teams (contains the code)
    target: str = "teams"

    def teams_url(self, teams_base: str) -> str:
        """Teams deep link: /l/chat/0/0?users=<recipient>&message=<text>.

        Teams opens the 1:1 chat with that user and prefills the compose box
        with the message — no extension needed for the fill. The extension
        additionally captures the payload (for send detection / auto-send /
        auto-Mark-Sent) via its Discord content script.
        """
        base = teams_base.rstrip("/")
        if base.endswith("/v2"):
            base = base[: -len("/v2")].rstrip("/")
        return (
            f"{base}/l/chat/0/0?users={quote(self.recipient, safe='')}"
            f"&message={quote(self.message, safe='')}"
        )


def build_message(code: str, task_id: str) -> str:
    return (
        f"Alpha verification code: {code}\n"
        f"Task: {task_id}\n"
        "Please reply with this code in Discord to complete your verification."
    )
