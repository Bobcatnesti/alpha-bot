# Alpha Bot

Local-first Discord verification bot for a student organization.

Join → upload SAI (Student Assessment Invoice) → local OCR → admin review
(approve / edit / reject) → one-time code sent to the student's school **Teams**
account (manually by an admin, via browser extension, or unattended scrape) →
student copies the code back in Discord → Verified role.

Full design: **[PLAN.md](PLAN.md)**. Step-by-step setup: **[docs/SETUP.md](docs/SETUP.md)**.

> Outlook is **not** used anywhere in this project. Teams is the only
> school-account channel.

> **Clean rebuild in progress:** this v1 implementation is being rebuilt
> human-led (human drives, AI coaches) at
> **[Bobcatnesti/alpha-bot-rebuild](https://github.com/Bobcatnesti/alpha-bot-rebuild)**.
> This repo stays as the working reference implementation.

## Quickstart (new machine)

Prerequisites:

- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Python ≥3.11 (uv can install it: `uv python install 3.12`)
- **Tesseract OCR binary** (system package, `eng` data):
  - Windows: [UB-Mannheim Tesseract installer](https://github.com/UB-Mannheim/tesseract/wiki),
    then set `TESSERACT_CMD` in `.env` if it isn't on `PATH`
  - Linux/Pi: `sudo apt install tesseract-ocr`
- A Discord bot application (Developer Portal) with **Server Members** and
  **Message Content** privileged intents enabled

```powershell
uv sync --extra dev        # or: uv sync --group dev  (see pyproject)
cp .env.example .env       # fill in token, guild/role/channel IDs
uv run alpha-bot
```

Optional scrape provider (Phase 6, Teams only):

```powershell
uv sync --extra scrape
uv run playwright install chromium
```

Optional fallback OCR engine — RapidOCR (PaddleOCR models on ONNX, no
PaddlePaddle framework, no system binary). `OCR_ENGINE=auto` uses Tesseract when
installed and falls back to RapidOCR when it isn't or extraction scores poorly:

```powershell
uv sync --extra rapid
```

## Server setup checklist

1. Create exactly two roles: `Verified` (above) and `Unverified` (below).
   There is **no Admin role** — admins are members with Discord's
   Administrator permission (server owner). Move the **bot's role above** both.
   Give `Unverified` no View/Send permissions and `Verified` View/Send/Read
   History/Connect. `alpha!setup` then applies per-channel overwrites:
   Unverified is denied view/send/read/connect everywhere **except**
   `#verify-here`, which they can view (Send denied — the button still works).
2. Channels: `#verify-here` (visible to Unverified), `#admin-reviews`,
   `#admin-code-tasks`, `#audit-log` (last three: administrators + bot only).
3. Invite the bot with: Manage Roles, Manage Channels, Send Messages, Embed Links,
   Read Message History, Manage Messages, View Channel.
4. Fill `.env` (`.env.example` documents every key: at minimum `DISCORD_TOKEN`
   and `GUILD_ID`), then provision the server in one command:
   `uv run --extra rapid python scripts/setup_server.py` — creates the two
   roles + four channels, applies the Unverified lockout, and writes all IDs
   back into `.env`. On first bot run it also auto-creates a **hidden**
   `#alpha-logs` channel (private category; only the bot and
   Administrator-permission members can access it) — set `LOG_CHANNEL_ID` to
   use your own channel instead.
5. Start the bot (`uv run --extra rapid alpha-bot`), then in `#verify-here` an
   admin runs `alpha!setup` to post the Start Verification button/embed.
   Full walkthrough (app creation, invite permissions, engines, VLM, ops):
   **[docs/SETUP.md](docs/SETUP.md)**.

## How admins use it

| Step | Where | Action |
|---|---|---|
| Review an SAI | `#admin-reviews` | **Approve** / **Edit fields** / **Reject** (preset reason or custom) |
| Borderline photo | `#admin-reviews` (🟡) | Read the image, fix fields in Edit, approve — or request a retake |
| Send a code (manual) | `#admin-code-tasks` | Copy recipient + message → Teams new chat → Send → **Mark Sent** |
| Send a code (extension) | `#admin-code-tasks` | Click the task link → verify the person in Teams → press Send (extension auto-clicks Mark Sent in Discord) |
| Send a code (scrape) | `#admin-code-tasks` | **Auto-send (scrape)** button; falls back to a manual task on any failure |
| Student locked out | DM/thread | Staff can reset attempts from the review/task messages |

Students who upload a wrong/unreadable photo get specific retake guidance from the
bot automatically (wrong document, cropped top, blurry, covered by receipt, …) and
can press **Talk to an admin** at any time.

## Browser extension (optional, recommended)

`extension/` is an unpacked Manifest V3 extension for Chrome/Edge **and Firefox**
(one codebase; `api.js` wraps the `chrome.*`/`browser.*` differences):

- **Chrome/Edge/Brave:** `chrome://extensions` → Developer mode → **Load unpacked**
  → select `extension/` (uses `manifest.json`).
- **Firefox (≥121):** `about:debugging#/runtime/this-firefox` → **Load Temporary
  Add-on…** → select `extension/manifest.firefox.json`. Temporary add-ons unload
  when Firefox restarts — for a permanent install, sign it via
  [web-ext](https://extensionworkshop.com/documentation/develop/webextension-packaging-and-signing/)
  / AMO, or keep the folder and reload it each session.

Then open Discord and Teams once so the content scripts register, and toggle
auto-fill / auto-mark-sent in the extension options.

The extension never sends anything itself: it fills the Teams chat, the admin
presses Send, and the extension then auto-clicks **Mark Sent** in the Discord tab.

## Privacy rules (non-negotiable)

- OCR runs **locally**; SAIs never go to a cloud API.
- The SAI `PASSWORD:` and `ADDRESS:` fields are never extracted or stored.
- Uploaded images are deleted after 30 days (auto-bounced bad photos immediately).
- `.env`, `data/`, databases, uploaded images, and browser profiles are git-ignored.
  **Never commit a real SAI.** Tests use a synthetic fake invoice.

## Development

```powershell
uv sync --extra dev
uv run pytest          # unit tests (no Discord token or Tesseract needed)
uv run ruff check .
```

`uv.lock` is committed: every machine installs identical dependency versions.
Update with `uv lock --upgrade-package <name>` and commit the lockfile change.

## Operations

- **Keep it alive:** use `scripts/watch-alpha-bot.ps1` (Windows Task Scheduler) or
  `scripts/alpha-bot.service` (Linux/systemd). State is in SQLite, so restarts are safe.
- **Back up:** copy `data/alpha_bot.db` (and `data/uploads/` if you must) while the
  bot is stopped.
- **Multi-node (Phase 2):** run `alpha-bot-leader` on each node with a **shared**
  Postgres `DB_PATH` — see PLAN.md §12. Single-node SQLite is the default.
- **Logs:** stdout/stderr via your service manager; level via `LOG_LEVEL`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `TesseractNotFoundError` in logs | Install the Tesseract binary; set `TESSERACT_CMD` |
| Bot doesn't react in DMs | Enable Message Content intent; allow DMs from server members |
| Role assignment fails | Bot role must be **above** Unverified/Verified |
| No `#alpha-logs` channel | Grant the bot **Manage Channels** (or set `LOG_CHANNEL_ID`); logs still go to console |
| OCR fields all 🔴 | Check photo gates (§8 in PLAN.md); admin Edit path still works |
| Extension doesn't fill Teams | Load unpacked again after browser update; check the options toggles; manual path always works |
| Scrape task filed instead of auto-send | Session expired/MFA — log in once in the profile browser, or just use the manual task |
