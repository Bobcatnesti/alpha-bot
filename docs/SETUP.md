# Alpha Bot — Setup Guide

Everything needed to go from an empty folder to a working verification server:
Discord app, bot token, server provisioning, configuration, first live test,
optional OCR/VLM engines, and day-2 operations. Design background: [PLAN.md](../PLAN.md).

## How it works (30-second version)

```
Student joins ─► Unverified role (locked out of everything except #verify-here)
  ─► Start Verification ─► uploads SAI photo (DM or private thread)
  ─► local OCR (Tesseract/RapidOCR rescue pipeline) ─► admin Approve/Edit/Reject
  ─► code sent to student's school Teams account (manual / extension / scrape)
  ─► student replies code in Discord ─► Verified role
```

## 1. Prerequisites (per machine)

| Thing | Why | Install |
|---|---|---|
| Python ≥ 3.11 + [uv](https://docs.astral.sh/uv/getting-started/installation/) | Bot runtime; `uv` makes every machine identical via `uv.lock` | `uv python install 3.12` if needed |
| Discord account + a server you admin | You create the bot app and invite it | — |
| Tesseract (optional but recommended) | Primary OCR engine; tiny and fast on printed forms | Windows: [UB-Mannheim installer](https://github.com/UB-Mannheim/tesseract/wiki) · Linux/Pi: `sudo apt install tesseract-ocr` |
| (~15 MB model files) | RapidOCR fallback downloads its ONNX models on first use | Automatic with `--extra rapid` |

Everything else (Discord.py, Pillow, SQLite, RapidOCR models at runtime) comes
from `uv sync`. No cloud services, no API keys, no paid anything.

## 2. Create the Discord application + bot

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) → **New Application** → name it (e.g. `Alpha Bot`) → agree to terms → Create. (A captcha may appear — solve it in your browser.)
2. Left sidebar → **Bot** page:
   - **Privileged Gateway Intents:** enable **Server Members** and **Message Content**, then Save. (Server Members lets the bot react to joins; Message Content lets it read DM uploads.)
   - Leave **Public Bot** on for now (you invite it to your own server).
3. Get the token: **Reset Token** → confirm → **authenticate with your password/passkey/2FA** (Discord requires this — there is no way around it, by design) → copy the token immediately.
   - ⚠️ **Treat the token like a password.** Never commit it, never paste it in chat/issues. It goes only into the local `.env` file (git-ignored). Anyone with it owns your bot.
4. Note the **Application ID** from the URL (`.../applications/<APP_ID>/...`) — you'll need it for the invite link.

## 3. Create (or choose) the server and invite the bot

Create a server in Discord (name it after the org/bot), then invite the bot with
this URL (replace `<APP_ID>`):

```
https://discord.com/oauth2/authorize?client_id=<APP_ID>&permissions=268528720&scope=bot%20applications.commands
```

Permission bits used above (least-privilege): Manage Roles, Manage Channels,
View Channel, Send Messages, Embed Links, Read Message History, Manage Messages,
Add Reactions. For a quick test you may use `permissions=8` (Administrator);
reduce it afterwards using the list above.

In the authorize screen: pick the server → Continue → Authorize (captcha may appear).

## 4. Provision roles + channels (one command)

With the bot in the server and a filled `.env` (next section, token + `GUILD_ID`
at minimum), run:

```powershell
uv run --extra rapid python scripts/setup_server.py
```

This creates/finds everything and writes the IDs back into `.env` (idempotent —
safe to re-run):

- **Roles (exactly two custom roles):** `Unverified` (no permissions), `Verified`
  (View/Send/Read/Connect). There is deliberately **no Admin role** — admins are
  members with Discord's *Administrator permission* (the server owner).
- **Channels:** `#verify-here`, `#admin-reviews`, `#admin-code-tasks`, `#audit-log`
  (last three hidden from `@everyone` and `Verified`; administrators bypass
  overwrites in Discord, so admins + bot only).
- **Unverified lockout:** every other channel gets Unverified deny
  View/Send/Read/Connect and Verified allow. `#verify-here` itself is viewable
  by Unverified with Send denied (the Start button is an interaction, not a
  message, so onboarding still works).

After provisioning, check Role Hierarchy in Server Settings: the bot's role must
sit **above** `Verified` and `Unverified` (drag it up). The bot also auto-creates
a hidden `#alpha-logs` channel (private category) on first run for its own logs.

## 5. Configure `.env`

Copy `.env.example` → `.env` and fill in. Keys grouped:

| Group | Keys | Notes |
|---|---|---|
| Discord | `DISCORD_TOKEN`, `GUILD_ID`, `COMMAND_PREFIX` | Token from §2; the rest mostly auto-filled by the provisioning script |
| Roles/channels | `UNVERIFIED_ROLE_ID`, `VERIFIED_ROLE_ID`, `VERIFY_CHANNEL_ID`, `REVIEW_CHANNEL_ID`, `TASK_CHANNEL_ID`, `AUDIT_CHANNEL_ID`, `LOG_CHANNEL_ID` (optional) | Written by `setup_server.py`; `LOG_CHANNEL_ID` blank = auto-create hidden `#alpha-logs` |
| Policy | `DOMAIN_WHITELIST` (default `sti.edu.ph`), `ALLOWED_BRANCHES` (blank = all), `MAX_*_ATTEMPTS`, `CODE_TTL_*`, `IMAGE_RETENTION_DAYS=30`, `POST_RETENTION_DAYS=30`, `CODE_DEFAULT_EXECUTOR=manual\|extension\|scrape`, `TEAMS_URL` | Domain whitelist accepts any subdomain suffix (e.g. `@campus.sti.edu.ph`) |
| OCR | `OCR_ENGINE=auto\|tesseract\|rapid\|ocrs\|paddle`, `TESSERACT_CMD`, `OCRS_CMD`, `OCR_MIN_FIELD_CONFIDENCE` | See §8 |
| VLM rescue | `VLM_ENABLED`, `VLM_URL`, `VLM_MODEL`, `VLM_TIMEOUT_SECONDS`, `VLM_MAX_IMAGE_SIDE` | See §9 |
| Scrape | `SCRAPE_ENABLED`, `SCRAPE_HEADLESS` | See §7 |
| Runtime | `DATA_DIR`, `DB_PATH`, `LOG_LEVEL`, `NODE_MODE`, `NODE_ID` | Multi-node: §10 |

## 6. Run the bot + first live test

```powershell
uv sync --extra dev --extra rapid   # one-time (dev optional at runtime)
uv run --extra rapid alpha-bot
```

Watch the console / `#alpha-logs` for `logged in as …`. Then, as a server admin
in `#verify-here`, run:

```
alpha!setup
```

This re-applies the Unverified lockout overwrites and posts the **Start
Verification** button. Now test end-to-end (use a second/test Discord account
as the student if you can):

1. Student joins → gets `Unverified`, bot DMs the photo instructions (or they press **Start Verification** → private thread).
2. Student uploads an SAI photo. No test file handy? Generate synthetic ones:
   `uv run python scripts/generate_synthetic_sai.py` → `test-data/synthetic/dirty/` (fake data, clean + dirty variants, `manifest.json` has ground truth — never commit real SAIs).
3. Bot OCRs locally and posts the review in `#admin-reviews`. Admin: **Approve**, **Edit fields** (fix OCR mistakes), or **Reject** (preset reason → student DM'd the reason, can re-upload).
4. Approval creates a code task in `#admin-code-tasks` (recipient + code message + buttons). Send it via §7, click **Mark Sent**.
5. Student replies with the 6-digit code in DM/thread → bot assigns `Verified`, removes `Unverified`, posts confirmation. Done — and the SAI image auto-deletes after 30 days.

Bad photos are expected: dirty-but-genuine SAIs route to the admin-assisted
queue (admin reads the image and fixes fields); only wrong documents and
genuinely cropped-off identity bands bounce with retake guidance.

## 7. Sending the Teams code (three executors)

All three consume the same task payload (`recipient + message/code + task id`);
only *who clicks* differs:

1. **Manual (default):** admin copies recipient + message from the task embed →
   Teams → New chat → paste → Send → click **Mark Sent** in Discord.
2. **Browser extension (recommended daily driver):** load `extension/` unpacked
   (Chrome/Edge: `chrome://extensions` → Developer mode → Load unpacked;
   Firefox ≥121: `about:debugging` → Load Temporary Add-on → `manifest.firefox.json`;
   sign via AMO for permanence). Admin clicks the task's **Open Teams** button →
   Teams opens the 1:1 chat with the code message **prefilled** (deep link
   `/l/chat/0/0?users=<email>&message=<text>`; without the extension this still
   works — just verify the person and press Send) → extension detects the
   prefilled box / auto-clicks **Mark Sent** in the Discord tab after Send.
   The extension never sends anything itself unless you tick **Auto-send** in
   its dashboard options (then its poller opens Teams per pending task and
   clicks Send; keep the bot running with `LOCAL_API_ENABLED=true` for that).
3. **Scrape (unattended, optional):** `uv sync --extra scrape` +
   `uv run playwright install chromium`, set `SCRAPE_ENABLED=true`, and log the
   profile in once interactively (`scripts/`/provider login helper — no passwords
   are stored by the bot). The bot then sends via Teams itself and falls back to
   a manual task on any login/MFA/UI failure.

Teams prerequisite: test once that your school accounts can chat/other-message
each other (some tenants restrict student→student chat). The code proves control
of the school Teams account either way.

## 8. OCR engines

Auto order: **Tesseract → RapidOCR** (rescue variants + per-field ensemble merge
in between). Install extras per machine: `uv sync --extra rapid` (default
fallback, ONNX models download on first use), plus the Tesseract system binary
(§1) for the primary. Optional experiments, all behind the same interface:

- `OCR_ENGINE=ocrs` — Rust engine (`cargo install ocrs-cli --locked`, or a prebuilt
  binary; set `OCRS_CMD`). Fast, but weaker field accuracy in our benchmark.
- `OCR_ENGINE=paddle` — official PaddleOCR (`uv sync --extra paddle`; heavy
  PaddlePaddle dependency + `setuptools`). Benchmarked slower/less accurate here.
- Benchmarks (204 synthetic cases): RapidOCR+Tesseract ensemble routes 96% of
  dirty SAIs correctly and bounces 42/42 wrong documents; see PLAN §14.

## 9. VLM rescue pass (optional, for unreadable photos)

For uploads that stay unrecoverable after traditional OCR (extreme blur, severe
rotation/perspective), a small vision-language model can extract the fields by
prompt. It runs **rescue-only**, behind validators + admin approval.

- **Dev/eval:** Ollama (`winget install Ollama.Ollama`, `ollama pull qwen2.5vl:3b`),
  serve on `:11434`, set `VLM_ENABLED=true` (defaults already point there).
- **Production (performance):** raw **llama.cpp `llama-server`** with a quantized
  GGUF (SmolVLM/Qwen2.5-VL class) — pick the fastest backend for the host
  (CUDA/Vulkan/AVX-512), cap vision tokens (`--image-max-tokens`), keep the model
  resident. Set `VLM_URL` to its OpenAI-compatible endpoint
  (`http://127.0.0.1:11434/v1/chat/completions` style) and `VLM_MODEL` accordingly.
  Expect CPU-only inference to take minutes/image — that's why it's rescue-only
  with `VLM_TIMEOUT_SECONDS` enforced.

## 10. Operations

- **Keep it alive:** `scripts/watch-alpha-bot.ps1` (Windows/Task Scheduler) or
  `scripts/alpha-bot.service` (systemd). All state is in SQLite, so restarts are safe.
- **Multi-node:** run `uv run --extra rapid alpha-bot-leader` on each machine.
  Only the lease-holder connects to Discord; killing it fails over to a standby
  in ~35–60s. True multi-machine needs a **shared database** (Postgres on the LAN —
  the repo layer is swappable) **and shared upload storage**; SQLite works
  multi-process on one host. Never run `alpha-bot` directly on two machines.
- **Back up:** copy `.env` (secrets!), `data/alpha_bot.db`, and `data/uploads/`
  while stopped. Never commit any of them.
- **Update:** `git pull` → `uv sync --extra dev --extra rapid` → restart.
  `uv.lock` is committed so every machine resolves identical versions.
- **Logs:** console/stderr plus the hidden `#alpha-logs` Discord channel and
  `#audit-log` event trail. Retention deletes SAI images (and their review
  messages) after `IMAGE_RETENTION_DAYS` (default 30).
- **Auto-delete old posts:** after `POST_RETENTION_DAYS` (default 30) the
  cleanup deletes review + code-task messages at retention and the whole
  admin forum post for finished (verified/rejected/expired/cancelled)
  verifications; a daily sweep also removes orphan/duplicate forum posts.
  Set `POST_RETENTION_DAYS=0` to keep finished posts forever as a roster.

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| Bot ignores `alpha!setup` / uploads | Enable **Message Content** intent in the Dev Portal and re-save; restart bot |
| Bot can't assign roles | Bot role must be **above** Verified/Unverified; keep Manage Roles permission |
| Unverified can see channels | Re-run `alpha!setup` (applies overwrites) or `setup_server.py`; check role hierarchy |
| DM never arrives | Student DMs closed for server members — the `#verify-here` button/thread flow is the fallback |
| OCR says "engine none" | Install an engine: `uv sync --extra rapid` and/or Tesseract binary (`TESSERACT_CMD`) |
| OCR fields all 🔴 | Normal for very dirty photos — admin uses **Edit** on the assisted review; check `OCR_ENGINE` |
| Extension doesn't fill Teams | Reload unpacked after browser updates; check options toggles; manual path always works |
| Scrape task filed instead of auto-send | Session expired/MFA — log in once, or just use the manual task |
| VLM timeouts | Lower `VLM_MAX_IMAGE_SIDE`, raise `VLM_TIMEOUT_SECONDS`, or move it to a GPU host — rescue-only by design |

## 12. Security & privacy checklist

- [ ] `.env` never committed/shared (it's git-ignored; double-check before pushing)
- [ ] Bot token rotated if it was ever pasted anywhere; least-privilege permissions on the invite
- [ ] `#admin-reviews` / `#admin-code-tasks` / `#audit-log` / `#alpha-logs` only visible to admins + bot
- [ ] OCR is fully local — SAIs never leave the machine except to your admins' Discord view during the 30-day window
- [ ] The SAI `PASSWORD:` and `ADDRESS:` fields are never extracted or stored
- [ ] Synthetic test data only in tests — never commit a real student's SAI (`test-data/` is git-ignored)
