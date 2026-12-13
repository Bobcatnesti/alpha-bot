"""Scrape executor (optional `[scrape]` extra): unsupervised Teams sending.

The bot drives a persistent Chromium profile that an admin logged into once,
interactively. No passwords are ever stored. Any login/MFA/UI failure raises
ScrapeFailed and the caller files a manual task instead — scraping must never
be a single point of failure.

Selectors are intentionally redundant (Teams DOM changes often); the spike in
Milestone 6 validates them against a real tenant.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from .base import CodeTaskPayload

log = logging.getLogger(__name__)

TEAMS_URL = "https://teams.microsoft.com/"

_TO_SELECTORS = [
    "input[placeholder*='name, email' i]",
    "input[aria-label*='To' i]",
    "input[data-tid='to-picker-input']",
    "div[role='searchbox'] input",
]
_MESSAGE_SELECTORS = [
    "div[contenteditable='true'][aria-label*='message' i]",
    "div[data-tid='ckeditor-content']",
    "div[contenteditable='true']",
]
_SEND_SELECTORS = [
    "button[data-tid='sendMessage']",
    "button[aria-label='Send']",
    "button[aria-label*='Send message' i]",
]


class ScrapeFailed(RuntimeError):
    pass


def _playwright():
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise ScrapeFailed(
            "playwright not installed — run: uv sync --extra scrape && uv run playwright install chromium"
        ) from exc
    return async_playwright


async def _first_visible(page, selectors: list[str], timeout_ms: int = 15000):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            await loc.wait_for(state="visible", timeout=timeout_ms)
            return loc
        except Exception:
            continue
    return None


class TeamsScrapeProvider:
    """Sends one Teams chat message per call using the persistent profile."""

    def __init__(self, profile_dir: Path, headless: bool = True):
        self.profile_dir = Path(profile_dir)
        self.headless = headless
        self._lock = asyncio.Lock()

    async def send(self, payload: CodeTaskPayload, timeout_s: int = 120) -> None:
        async with self._lock:  # single-flight: one browser, one send at a time
            await asyncio.wait_for(self._send_inner(payload), timeout=timeout_s)

    async def _send_inner(self, payload: CodeTaskPayload) -> None:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        async_playwright = _playwright()
        try:
            async with async_playwright() as pw:
                ctx = await pw.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir), headless=self.headless
                )
                try:
                    page = await ctx.new_page()
                    await page.goto(TEAMS_URL, wait_until="domcontentloaded")
                    await self._ensure_logged_in(page)

                    # New chat: press the compose/new-chat affordance if present.
                    new_chat = await _first_visible(
                        page,
                        ["button[aria-label*='New chat' i]", "button[data-tid='newChat']"],
                        timeout_ms=8000,
                    )
                    if new_chat is not None:
                        await new_chat.click()

                    to_field = await _first_visible(page, _TO_SELECTORS)
                    if to_field is None:
                        raise ScrapeFailed("Teams 'To' field not found (UI changed or not logged in)")
                    await to_field.click()
                    await to_field.fill(payload.recipient)
                    await page.wait_for_timeout(1200)
                    suggestion = await _first_visible(
                        page,
                        [
                            f"li:has-text('{payload.recipient}')",
                            f"[role='option']:has-text('{payload.recipient}')",
                            "[role='option']",
                        ],
                        timeout_ms=8000,
                    )
                    if suggestion is None:
                        raise ScrapeFailed(f"no Teams suggestion for {payload.recipient}")
                    await suggestion.click()

                    message = await _first_visible(page, _MESSAGE_SELECTORS)
                    if message is None:
                        raise ScrapeFailed("Teams message box not found (UI changed)")
                    await message.click()
                    await message.fill(payload.message)

                    send_btn = await _first_visible(page, _SEND_SELECTORS, timeout_ms=8000)
                    if send_btn is None:
                        raise ScrapeFailed("Teams Send button not found (UI changed)")
                    await send_btn.click()
                    await page.wait_for_timeout(1500)
                    # Best-effort verification: our text should now be in the thread.
                    body = await page.locator("body").inner_text()
                    if payload.message.splitlines()[0] not in body:
                        raise ScrapeFailed("sent message not confirmed in thread")
                finally:
                    await ctx.close()
        except ScrapeFailed:
            raise
        except Exception as exc:
            raise ScrapeFailed(str(exc)) from exc

    async def _ensure_logged_in(self, page) -> None:
        url = page.url.lower()
        body_hint = ""
        try:
            body_hint = (await page.locator("body").inner_text())[:500].lower()
        except Exception:
            pass
        if "login.microsoftonline" in url or "enter your" in body_hint or "sign in" in body_hint and "new chat" not in body_hint:
            raise ScrapeFailed(
                "Teams session not logged in (or MFA required). Open the profile "
                "browser once, log in manually, then retry — or use a manual task."
            )


async def login_interactive(profile_dir: Path) -> None:
    """One-time headed login so the persistent profile holds a session."""
    provider = TeamsScrapeProvider(profile_dir, headless=False)
    async_playwright = _playwright()
    provider.profile_dir.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            user_data_dir=str(provider.profile_dir), headless=False
        )
        page = await ctx.new_page()
        await page.goto(TEAMS_URL)
        print("Log in to Teams in the opened browser, then close it when done.")
        try:
            await page.wait_for_event("close", timeout=600_000)
        except Exception:
            pass
        await ctx.close()
