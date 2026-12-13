# Alpha Bot — Detailed Plan

Local-first Discord verification bot for a student organization.
A new member joins → uploads their **SAI (Student Assessment Invoice)** → local OCR
extracts the identity fields → an admin approves/edits/rejects → a one-time code is
sent to the student's **school Teams account** by an admin (manually, via a browser
extension, or unattended by the bot) → the student copies the code back into Discord
→ the bot grants the Verified role.

> **Outlook is out of scope.** Teams is the only school-account channel. There is no
> Outlook deeplink provider, no `outlook.js`, and no Microsoft Graph mail sending in
> this plan. If the school channel strategy ever changes, that is a separate plan.

## 0. Locked decisions

| Topic | Decision |
|---|---|
| Language / tooling | Python ≥3.11, managed with `uv` (`pyproject.toml` + `uv.lock`) |
| OCR | Local Tesseract only — no cloud OCR, no paid APIs (SAI = personal data) |
| Branch scope | Configurable domain/branch whitelist in `.env`; default = any `*.sti.edu.ph` |
| Data kept | Name, student number, school email, program, school year/term, branch, status/audit |
| Never extracted/stored | The SAI's `PASSWORD:` field, `ADDRESS:`, fees, course schedule |
| Image retention | 30 days (restricted admin flow), then auto-deleted; auto-bounced bad photos deleted immediately |
| Code direction | Code is sent **to** the student's school Teams account; student copies it back into Discord |
| Code target | **Teams only** |
| Code executors | Manual → Extension-assisted → Scrape (unattended) |
| Hosting | Single always-on local machine first (watchdog-restartable); active–passive multi-node later |

**Non-goals (MVP):** PDF uploads, Outlook/Graph sending, full multi-node deployment,
automatic fraud detection (the human admin review is the fraud check), auto-approval
of any kind.

## 1. Principles

1. **Local-first & private.** OCR, storage, and the bot all run on the org's own
   machine. Personal documents never leave it (the extension/scrape talk to Microsoft
   only as the admin's own logged-in browser session).
2. **Human in the loop.** The bot never approves a student by itself. It may bounce a
   clearly unusable photo for a retake, and it may route borderline photos to a human,
   but the final identity decision is always an admin's.
3. **Graceful degradation.** Every automated layer (OCR gates, extension, scrape) has
   the layer below it as fallback. No failure mode dead-ends a student.
4. **Small footprint.** Idle ≈50–80 MB RAM, Tesseract runs as a short-lived subprocess
   per upload, Chromium (scrape only) is an optional `uv` extra on one node only.
5. **Crash-safe.** All state in SQLite; nothing important lives only in memory.

## 2. Discord server setup (prerequisites)

**Roles** (the bot's role must sit *above* both in Role Hierarchy):
- `Unverified` — assigned on join; sees only `#verify-here` (+ rules).
- `Verified` — unlocks the server; assigned only after the Teams code step.
- `Admin/Officer` — reviews, edits, rejects, sends codes.

**Channels:**
- `#verify-here` — instructions + **Start Verification** button (visible to Unverified).
- `#admin-reviews` — OCR review posts (Admin + bot only).
- `#admin-code-tasks` — code-sending tasks (Admin + bot only; may merge with reviews).
- `#audit-log` — every state change (Admin + bot only).
- `#alpha-logs` — **auto-created by the bot** in a private `🔒 Alpha Bot Logs`
  category: the channel overwrites deny `@everyone` and allow only the bot and the
  admin role, so the bot's own logs live in a hidden channel only admins (and the
  bot) can access. Set `LOG_CHANNEL_ID` to use an existing channel instead;
  Python log records at/above `DISCORD_LOG_LEVEL` are batched there. If the bot
  lacks Manage Channels it logs to console only and warns.

**Bot app settings:** enable **Server Members** and **Message Content** privileged
intents; invite with Manage Roles, Manage Channels, Send Messages, Embed Links,
Read Message History, Manage Messages, View Channel.

**DM-closed fallback:** if the bot cannot DM a student, the `#verify-here` button
opens a **private thread** and the whole flow runs there.

## 3. Architecture

```
Student ──(DM / private thread)──► alpha-bot ──► SQLite (state) ──► data/uploads/ (30d max)
                                    │  │
                                    │  └────► Admin channels (reviews, code tasks, audit)
                                    ├──────► OCR pipeline (§7) + image-quality gates (§8)
                                    ├──────► Code providers: manual │ extension │ scrape
                                    └──────► Cleanup job: retention deletes, stale expiry
Admin browser ──► Teams tab (extension fills; admin presses Send)
              └─► Discord tab (extension auto-clicks "Mark Sent")
Bot host (optional) ──► Playwright Chromium ──► Teams tab (scrape: no human)
```

## 4. Repository layout

```
alpha-bot/
  PLAN.md                  # this file
  README.md                # setup/run/SOP quickstart
  pyproject.toml / uv.lock / .python-version
  .env.example             # every config key; copy to .env (git-ignored)
  .gitignore               # .env, data/, *.db, images, browser profile
  src/alpha_bot/
    main.py                # entrypoint: bot, cogs, recovery, cleanup loop
    config.py              # typed config from .env
    db.py                  # SQLite schema + migrations (schema_version in meta)
    repo.py                # all queries (SQLite now, Postgres later, same interface)
    state.py               # verification states + allowed transitions
    leader.py              # Phase 2 DB lease / fencing token
    leader_watchdog.py     # Phase 2: spawns bot only while holding the lease
    ocr/
      preprocess.py        # Pillow: EXIF-rotate, grayscale, autocontrast, variants
      extract.py           # Tesseract TSV word boxes → label-anchored fields
      validate.py          # regexes, domain whitelist, email↔number cross-check
      quality.py           # sharpness/brightness/crop/orientation metrics + routing
    cogs/
      onboarding.py        # join → role → DM/thread prompt → upload + retake guidance
      review.py            # Approve / Edit / Reject views + modals
      code_tasks.py        # Teams code tasks, Mark Sent, code checking, reissue
      cleanup.py           # 30-day retention, stale pending expiry, recovery reposts
    providers/
      base.py              # CodeProvider interface (target = Teams only)
      manual.py            # task embed with copyable recipient + message
      extension.py         # same task, payload embedded for the extension
      scrape.py            # OPTIONAL [scrape] extra: Playwright, persistent profile
  extension/
    manifest.json          # Chromium MV3 (service worker), host perms: discord.com, teams.*.microsoft.*
    manifest.firefox.json  # Firefox MV3 variant (background event-page scripts + gecko id, ≥121)
    api.js                 # cross-browser promise wrapper (chrome.* / browser.*) used by all scripts
    background.js          # "sent on Teams" → find Discord tab → trigger Mark Sent
    content/discord.js     # stores task payload on task-button click; auto-clicks Mark Sent
    content/teams.js       # fills Teams new-chat recipient + message; detects Send; never sends
    options.html/js        # toggles: auto-fill, auto-mark-sent
  scripts/                 # watchdog: Windows .ps1, Linux systemd sample
  tests/                   # unit: validators, extraction, quality gates, state machine, repo
```

**Dependencies:** `discord.py`, `Pillow`, `aiosqlite`, `python-dotenv`, `pytesseract`.
Dev: `pytest`, `pytest-asyncio`, `ruff`. Optional: `[scrape]` → `playwright`;
`[rapid]` → `rapidocr-onnxruntime` (fallback OCR engine, see §7).
**System dependency (not via uv):** the Tesseract binary (`eng` data) — Windows
installer or `apt install tesseract-ocr`. Preferred for its tiny footprint and
word-box TSV output, but **not required**: with the `[rapid]` extra installed,
`OCR_ENGINE=auto` uses RapidOCR (PaddleOCR's detection/recognition models exported
to ONNX — full PaddleOCR/PaddlePaddle is rejected for its package size, import
cost, and flaky ARM wheels on small nodes) whenever Tesseract is missing or its
extraction scores poorly. With neither engine available, OCR degrades to
admin-assisted reading and logs a clear warning.

## 5. Configuration (`.env`)

See `.env.example` for the authoritative list. Key groups: Discord token/IDs/role &
channel IDs; policy (`DOMAIN_WHITELIST`, `ALLOWED_BRANCHES`, attempt limits, code
TTLs, `IMAGE_RETENTION_DAYS=30`, `CODE_DEFAULT_EXECUTOR`); OCR (`TESSERACT_CMD`,
confidence threshold); storage (`DATA_DIR`, `DB_PATH`); runtime (`NODE_MODE`).

## 6. Data model & state machine

**`verifications`** — `id` (short public code `VFY-XXXXXX`), `discord_user_id`,
`guild_id`, `state`, extracted fields (`student_name`, `student_number`,
`school_email`, `program`, `school_year_term`, `branch`), `ocr_confidence` (JSON),
`image_route` (`standard|assisted`), `image_path`, `image_delete_at`,
`review_message_id/channel_id`, `rejection_reason`, `reviewed_by/at`,
`edited_by_admin`, counters (`upload_attempts`, `retake_attempts`, `code_attempts`),
`code_hash`, `code_plaintext` (**nulled on consume/expiry**), `code_expires_at`,
`code_executor`, `code_task_message_id/channel_id`, `code_sent_at`, `verified_at`,
timestamps.

**`audit_log`** — `id`, `verification_id`, `actor` (`student|admin|bot|extension|scrape`),
`action`, `details` (JSON), `created_at`. **Bounced photos keep only audit metadata**
(reason code + timestamp), never the image.

**`lease`** (Phase 2) — singleton: holder node id, heartbeat, expiry, fencing token.

**States:**
`awaiting_sai → ocr_processing → awaiting_review → approved_awaiting_code_task →
awaiting_code_reply → verified`
Branches: `awaiting_review → rejected` (re-upload allowed, attempts permitting),
any pending state → `expired` (7 days inactive) / `cancelled`. Terminal: `verified`,
`rejected`-final, `expired`, `cancelled`. One active verification per Discord user;
a second active record for the same student number / school email raises a
**duplicate warning** to the admin (never an auto-block).

## 7. OCR pipeline

1. **Preprocess (Pillow):** EXIF transpose → cap longest side ≈2200px → grayscale →
   autocontrast → binarize. Keep the original file for the admin; OCR works on copies.
2. **Extract (engine word boxes):** Tesseract TSV, or RapidOCR polygons when the
   fallback engine runs — both normalized to word boxes + confidences. Find label tokens
   (`STUDENT NAME:`, `STUDENT NUMBER:`, `MS OFFICE:`, `PROGRAM / YEAR LEVEL:`,
   `SCHOOL YEAR AND TERM:`, `DATE:`) including split pairs. Value = same-y-band words
   **right of the label**, stopping at the next label column (≈55% width) or line end.
   Per-field confidence = mean word confidence. The STI logo is **never** used for
   detection (stapled receipts cover it).
3. **Validate:** student number digits-only with configurable pattern (confirm format
   from several samples before hard-failing); email regex + `DOMAIN_WHITELIST` suffix;
   program/term patterns. **Soft cross-check:** the numeric suffix of the MS Office
   email should appear within the student number — mismatch = flag for admin, never
   an auto-reject (exact relationship confirmed against 3–5 samples in Milestone 2).
4. **Retry variants:** if labels/fields are insufficient, internally retry with
   rotations (×90/180/270), 2× upscale, threshold variants; keep the best result by
   (labels found, valid fields, mean confidence).

## 8. Non-standard picture handling (quality gates)

Inserted between upload and admin review. **What "standard" means:** upright, readable
photo whose top identity band is fully visible — STI branch header plus `STUDENT NAME`,
`STUDENT NUMBER`, `MS OFFICE`, `PROGRAM / YEAR LEVEL`, `SCHOOL YEAR AND TERM`, `DATE` —
not covered by the stapled receipt. The lower half (fees, schedule, signature) is
**not** required; a crop of the top section alone is acceptable (also keeps payment
details out of the upload).

### Detection
| Problem | Signal |
|---|---|
| Wrong document (ID card, receipt alone, portal screenshot, blank page) | Core labels mostly absent → low document score |
| Top cropped off | Lower tables visible, identity labels missing |
| Blurry / too far | Sharpness (edge energy on grayscale) below threshold |
| Dark / glare / shadow | Brightness mean + clipped highlight/shadow % |
| Rotated / skewed | EXIF → Tesseract OSD → rotation-scan fallback (§7.4) |
| Receipt covering fields | Labels found, their value band empty/obscured |
| Garbled values | Low per-field confidence / validator failure (`O` vs `0`, …) |

All thresholds are config, calibrated in Milestone 2 with consented good/bad samples.

### Routing
- **🟢 Standard** — gates pass → normal admin review.
- **🟡 Borderline/partial** — some fields extracted, quality marginal, or values
  garbled → **admin-assisted review**: image + best-guess fields, problem fields 🔴.
  Admin may Approve (after fixing in Edit), Request retake (preset reason), or Reject.
  OCR errors never auto-reject a student.
- **🔴 Wrong/unreadable** — wrong document, top cropped, severe blur/dark →
  **bot auto-bounces with specific feedback and posts nothing to the admin queue:**
  - `WRONG_DOCUMENT` → "This doesn't look like a Student Assessment Invoice…"
  - `CROPPED_TOP` → "The top is cut off — include the STI header and the Student Name / Number / MS Office lines."
  - `BLURRY` → "Move closer, tap to focus, keep the paper flat."
  - `RECEIPT_COVERING` → "Unfold/flatten the stapled receipt so the top fields are visible."
  - `TOO_DARK` / `GLARE` → lighting guidance.
  Feedback embed includes a generated **synthetic guide image** (fake values, no real
  student data) marking the required area. Auto-bounced images are **deleted
  immediately** after processing; retakes don't consume the hard attempt counter
  (separate retake counter, default 5). A **"Talk to an admin"** button is always
  available, and hitting the retake limit **escalates to a 🟡 admin-assisted case** —
  nobody is permanently locked out by the bot.

## 9. Admin review

Post in `#admin-reviews`: SAI image, fields table with per-field confidence
(🟢/🟡/🔴), cross-check result, route tag (🟢 standard / 🟡 assisted), duplicate
warnings. Buttons **Approve / Edit fields / Reject**:
- **Approve** — guards: domain whitelisted, required fields present (OCR or
  admin-filled). Message stamped decided-by/at, buttons removed → code-task stage.
- **Edit** — Modal prefilled with OCR values (or blank on the assisted path); saves
  with `edited_by_admin=1`; review re-rendered.
- **Reject** — Modal with **preset reasons** (`Can't read — blurry`, `Top cropped`,
  `Wrong document`, `Covered by receipt`, `Glare/shadow`, `Other…`) + free text →
  student DM'd the reason + retake prompt.

## 10. Teams code tasks (executors)

Shared payload for every executor: `{task_id (VFY-…), recipient_school_email,
message_text_with_code, executor, expiry}`. The task embed shows recipient and message
in copyable code blocks, instructions, and buttons **Mark Sent / Reissue code /
Cancel**, plus a link button to Teams carrying the payload in the URL fragment
(`#alpha-task=…&recipient=…&code=…`) for the extension to capture on click.

- **Manual:** admin clicks through to Teams, new chat to the exact school address,
  pastes the message, presses Send, clicks **Mark Sent** in Discord.
- **Extension:** Discord content script stores the payload on the task-button click;
  Teams content script types the recipient in the To field, clicks the matching
  suggestion, fills the message box (admin visually verifies the person), and
  **never sends**. Admin presses Send → extension detects the sent message →
  background script finds the Discord tab → auto-clicks that task's **Mark Sent**
  (or reopens the channel if the tab is closed) → bot DMs the student. The extension
  is an accelerator only: if it fails, the manual path still works.
- **Scrape (optional `[scrape]` extra):** Playwright persistent Chromium profile in
  `data/browser-profile/` (git-ignored; admin logs in once interactively; bot stores
  **no passwords**). Bot opens Teams, fills, selects the suggestion, sends, verifies
  the message in-thread, marks sent. Single-flight queue, send rate-limit, re-check
  thread before any retry (no duplicate codes). Login/MFA/UI-change failure →
  provider disables itself, files a manual task, alerts admins. Integrity rule: the
  recipient is validated against the approved record's school email in code, not
  just by the UI.

**Code rules (all executors):** `secrets`-generated 6-digit code; hashed at rest
(bound to student + record, accepted only from that student's DM/thread); manual/
extension TTL 48h (a human sends it), scrape TTL 30min; ≤5 attempts; resend cooldown
60s; reissue invalidates the previous code; plaintext nulled on consume/expiry.

**On correct code reply:** assign Verified role, remove Unverified, audit, DM
confirmation. Wrong codes decrement attempts; at the limit the record locks for
admin reset.

## 11. Retention & cleanup

Daily loop (and on startup): delete `image_path` + review Discord message when
`image_delete_at` passes (30 days from upload); purge plaintext codes of
expired/cancelled records; expire pendings inactive >7 days. Audit fields survive —
disputes reconstruct from audit + extracted fields, not the deleted image.
Auto-bounced (§8 🔴) images: deleted immediately, audit metadata only.

## 12. Reliability & multi-node

- **Phase 1:** single node; SQLite WAL; startup recovery (re-queue stuck
  `ocr_processing`, re-attach review/task views to existing messages, repost stale
  tasks); watchdog scripts (`scripts/`) auto-restart with backoff.
- **Phase 2:** leader-only gateway connection. Lease acquired atomically in the
  shared DB with a fencing token; heartbeat 10s, expiry ≈35s; every mutation
  re-checks lease+fencing in-transaction (split-brain safe); `leader_watchdog`
  spawns the bot subprocess **only while holding the lease** (standbys never open a
  gateway connection). Multi-machine requires a shared Postgres — SQLite on a
  network share is explicitly unsupported.

## 13. Security & privacy

- Secrets only in `.env`; `.env`, DB, uploads, browser profile, and any sample images
  are git-ignored. Never commit a real SAI: repo tests use a **synthetic fake SAI**
  (same layout, invented values).
- Consent line in the DM template: image used only for verification, visible only to
  admins, deleted after 30 days. No `PASSWORD:`/`ADDRESS:` extraction, ever.
- Admin channels role-locked; uploads stored under random filenames, never the
  student number.
- Rate limits: upload/retake/code attempts, resend cooldown, scrape sends/hour.
- Audit every transition (actor, action, timestamp) for dispute reconstruction.

## 14. Testing

- **Unit:** validators (whitelist suffix, email↔number soft check), label extraction
  from synthetic word boxes, quality-gate classification, state-transition guards,
  code hash/attempt/expiry logic, repo CRUD.
- **Synthetic image fixtures:** generated fake SAI + transforms — blur, darken,
  glare, crop-top, rotate 90°/180°, field covered, mock ID-card "wrong document".
  Acceptance per fixture: correct route (🟢/🟡/🔴), correct feedback code, and no
  🔴/🟡 image reaches the code stage without an admin decision.
- **Manual QA matrix:** DM-open and DM-closed students; stapled-receipt photo;
  reject→re-upload loop; wrong/expired code; reissue; extension fill + auto-Mark-Sent
  on Teams; extension absent (manual path); scrape with expired session (fallback
  task filed); kill bot mid-OCR and mid-task → recovery; cleanup with
  `IMAGE_RETENTION_DAYS=0` override test value.
- **Feasibility spikes (time-boxed, findings → README):** (1) admin school account
  can Teams-chat a student (incl. other branch); (2) Teams To-field typing +
  suggestion-click technique; (3) auto-clicking Discord's Mark Sent button from the
  extension.

## 15. Milestones

0. **Repo hygiene:** `uv` skeleton, `.gitignore`, `.env.example`, synthetic-SAI test
   generator; confirm no real SAI image is tracked.
1. **Skeleton:** bot online, roles/channels (§2), join → Unverified → DM/thread
   prompt, watchdog scripts.
2. **OCR + quality gates + routing:** §7–§8; acceptance = correct extraction and
   routing on the synthetic set + ≥3 real consented phone photos (any branch),
   thresholds calibrated, admin Edit path works on 🟡 cases.
3. **Review loop:** Approve/Edit/Reject (§9), DM templates, audit log.
4. **Manual Teams tasks + code reply → Verified:** acceptance = full end-to-end with
   a test student using manual executor only.
5. **Extension (Teams):** §10 extension flow; acceptance = admin's only actions are
   "click task, verify person, press Send."
6. **Scrape spike:** Playwright Teams send behind `[scrape]`; acceptance = unsupervised
   send to a test student, clean fallback on forced session expiry.
7. **Hardening & Phase 2 (optional):** retention cleanup verified end-to-end,
   leader lease + second-machine install drill from README alone.

## 16. Risks

| Risk | Mitigation |
|---|---|
| Phone-photo quality (blur/glare/crop) | §8 gates + guided retakes + admin-assisted path |
| Forged/edited SAI | Human visual review (§9) + email↔number cross-check + Teams code proof |
| Tenant blocks student→student Teams chat | Spike 1 first; all executors share one payload so the flow survives a target swap later |
| Teams/Discord DOM changes break extension/scrape | Manual executor always available; selectors isolated per file |
| Scrape account flagged / MFA wall | Persistent human-logged-in profile, rate limits, instant fallback to manual |
| Admin bottleneck at enrollment peak | Extension tier, preset reasons, task claiming by any admin |
| Bot offline | Watchdog restart + DB-persisted state + startup recovery; Phase 2 failover |
| Personal-data exposure | §13 (local-only, minimization, 30-day deletion, git-ignore discipline) |

## 17. Open defaults (changeable in `.env`, none block the build)

Student-number format pattern (confirm from samples); exact email-suffix rule;
retake limit (5); code TTLs (48h manual / 30min scrape); whether `#admin-code-tasks`
is its own channel; PDF upload support (post-MVP `[pdf]` extra if students send PDFs).
