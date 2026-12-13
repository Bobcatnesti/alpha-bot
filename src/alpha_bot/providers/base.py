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
        """Discord link-button URL. Teams itself ignores the fragment params;
        the browser extension captures them on click (discord.js) and fills
        the chat. Without the extension this just opens Teams."""
        fragment = (
            f"alpha-task={quote(self.task_id)}"
            f"&recipient={quote(self.recipient)}"
            f"&code={quote(self.message)}"
            f"&executor={quote(self.executor)}"
        )
        base = teams_base.rstrip("/")
        sep = "" if base.endswith("#") else "#"
        return f"{base}{sep}{fragment}" if base else f"#{fragment}"


def build_message(code: str, task_id: str) -> str:
    return (
        f"Alpha verification code: {code}\n"
        f"Task: {task_id}\n"
        "Please reply with this code in Discord to complete your verification."
    )
