"""Extension executor: same bot-side task as manual; the magic is client-side.

The Discord task link carries the payload in its fragment. The extension's
discord.js content script stores it on click, teams.js fills the Teams new-chat
box, the admin presses Send, and the extension auto-clicks "Mark Sent" back in
the Discord tab. Bot-side there is nothing extra to run — hence this module
only stamps the executor and documents the contract.
"""

from __future__ import annotations

from .base import CodeTaskPayload, build_message


def extension_payload(task_id: str, recipient: str, code: str) -> CodeTaskPayload:
    return CodeTaskPayload(
        executor="extension",
        task_id=task_id,
        recipient=recipient,
        message=build_message(code, task_id),
    )
