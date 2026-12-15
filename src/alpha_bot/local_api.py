"""Localhost API + dashboard page for the browser extension.

Binds 127.0.0.1 only. The extension dashboard (options page) and its
auto-send poller use:
  GET  /api/tasks            pending code tasks (approved, awaiting send)
  POST /api/tasks/{id}/sent  mark a task sent (same path as the Discord button)
  GET  /                     tiny status page listing pending tasks

Auth: if LOCAL_API_TOKEN is set, requests must send it as X-Alpha-Token.
With no token set, loopback-only binding is the boundary (dev convenience).
"""

from __future__ import annotations

import html
import logging
from typing import TYPE_CHECKING

from aiohttp import web

from . import state as st
from .providers.base import build_message
from .repo import Verification

if TYPE_CHECKING:
    from .main import AlphaBot

log = logging.getLogger(__name__)


def task_payload(verification: Verification) -> dict:
    return {
        "task_id": verification.id,
        "recipient": verification.school_email,
        "message": build_message(verification.code_plaintext or "", verification.id),
        "executor": verification.code_executor or "extension",
        "target": "teams",
        "expires_at": verification.code_expires_at,
        "discord_user_id": verification.discord_user_id,
    }


def create_app(bot: AlphaBot) -> web.Application:
    cfg = bot.config

    @web.middleware
    async def cors_middleware(request: web.Request, handler):
        if request.method == "OPTIONS":
            resp = web.Response()
        else:
            resp = await handler(request)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "X-Alpha-Token, Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return resp

    app = web.Application(middlewares=[cors_middleware])

    def authorized(request: web.Request) -> bool:
        if not cfg.local_api_token:
            return True
        return request.headers.get("X-Alpha-Token", "") == cfg.local_api_token

    async def health(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "alpha-bot-local-api"})

    async def list_tasks(request: web.Request) -> web.Response:
        if not authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        records = await bot.repo.list_by_states((st.APPROVED_AWAITING_CODE_TASK,))
        tasks = [task_payload(v) for v in records if v.code_plaintext]
        return web.json_response({"tasks": tasks})

    async def mark_sent(request: web.Request) -> web.Response:
        if not authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        vid = request.match_info["vid"]
        from .cogs.code_tasks import mark_code_sent
        ok = await mark_code_sent(bot, vid, actor="extension")
        return web.json_response({"ok": ok, "task_id": vid}, status=200 if ok else 409)

    async def dashboard(_request: web.Request) -> web.Response:
        records = await bot.repo.list_by_states((st.APPROVED_AWAITING_CODE_TASK,))
        items = "".join(
            f"<li><b>{html.escape(v.id)}</b> → {html.escape(v.school_email)} "
            f"<small>(expires {html.escape(v.code_expires_at)})</small></li>"
            for v in records if v.code_plaintext
        ) or "<li>No pending code tasks.</li>"
        body = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Alpha Bot — local dashboard</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;background:#111;color:#eee}}
code{{background:#222;padding:2px 6px;border-radius:4px}} a{{color:#8ab4ff}}</style></head>
<body><h1>Alpha Bot — pending Teams code tasks</h1>
<p>Auto-send is driven by the <b>Alpha Verify browser extension</b> (its dashboard/options page).
This page is a read-only status view.</p><ul>{items}</ul>
<p><small>API: <code>GET /api/tasks</code> · <code>POST /api/tasks/&lt;id&gt;/sent</code> · bound to 127.0.0.1:{cfg.local_api_port}</small></p>
</body></html>"""
        return web.Response(text=body, content_type="text/html")

    app.router.add_get("/api/health", health)
    app.router.add_get("/api/tasks", list_tasks)
    app.router.add_post("/api/tasks/{vid}/sent", mark_sent)
    app.router.add_get("/", dashboard)
    return app


async def start_local_api(bot: AlphaBot) -> web.AppRunner:
    runner = web.AppRunner(create_app(bot))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", bot.config.local_api_port)
    await site.start()
    log.info("local API listening on 127.0.0.1:%s (token %s)", bot.config.local_api_port,
             "set" if bot.config.local_api_token else "unset (loopback only)")
    return runner
