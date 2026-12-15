# Alpha Bot — Session Summary (context compaction)

> Everything needed to resume this project in a fresh session without re-deriving
> decisions. Repo: https://github.com/Bobcatnesti/alpha-bot (public, branch `master`).

## Resume in 60 seconds

```powershell
cd C:\Users\ascen\Documents\alpha-bot
uv sync --extra dev --extra rapid
uv run --extra rapid alpha-bot        # token already in local .env (git-ignored)
```

- Bot is **not currently running** (last shell session timed out after 30 min).
- Discord app **Alpha Bot** (`1582242751380983923`) and server **Alpha Bot**
  (`1582023314535219345`) already exist; roles/channels are provisioned (IDs in `.env`).
- First thing to finish: the **Teams deep-link migration** (§9) + one auto-send live test (§11).

---

## 1. Goal and final flow

Discord verification bot for a student organization. A new member must prove they
are a real student of the school:

1. Join server → **Unverified** role (hard lockout, §3) → bot **auto-DMs** them
   (no commands needed from students or admins).
2. Student uploads a **SAI (Student Assessment Invoice)** photo in the DM or in a
   private `verify-*` thread (started via the Start Verification button in `#verify-here`).
3. **Local OCR** (never cloud) extracts name / student number / school email /
   program / term / branch. Dirty phone photos are the normal input (§6).
4. Admin reviews in the **admin forum post** for that student: see SAI image +
   extracted fields, then **Approve**, **Edit fields**, **Reject with reason**,
   or **Request clearer photo** (with a reason dropdown — §5).
5. On approval, a **Teams code task** appears in the same forum thread: admin sends
   a 6-digit code to the student's school Teams account (manual paste, browser
   extension fill, or bot scrape), clicks **Mark Sent**.
6. Student replies with the code in Discord → **Verified** role granted.
   Forum post title tracks the stage throughout (`🔍 In Review` → `✅ Approved`
   → `📩 Code Sent` → `🎉 Verified` / `🚫 Rejected` / `📥 Uploaded`).

## 2. Locked decisions

| Topic | Decision |
|---|---|
| Stack | Python ≥3.11 + `uv`; discord.py; SQLite (WAL); Pillow; no paid/cloud services |
| OCR | Tesseract primary (system binary, optional) → RapidOCR fallback (pip, ONNX); rescue variants + per-field ensemble merge |
| SAI fields kept | Name, student number, MS Office email, program, term, branch. **Never** the SAI `PASSWORD:` or `ADDRESS:` fields |
| SAI reality | Fixed STI invoice layout; only values change. Stapled payment receipt sits at the top-left logo and covers ~⅓–½ of the page unless flipped behind it |
| Retention | SAI images 30 days, then auto-deleted (file + review message); auto-bounced bad photos deleted immediately |
| Branch/domain | Configurable whitelist (default any `*.sti.edu.ph`); branch restriction optional |
| Roles | **Exactly two custom roles**: `Unverified`, `Verified`. **No Admin role** — admins = Discord Administrator permission (server owner). Bot's managed role + `@everyone` don't count |
| Unverified access | Denied view/send/read/connect in every channel **except** `#verify-here` (view-only, Send denied — button interactions still work). DM flow unaffected |
| Admin surface | **Forum-first**: one private forum post per student contains review + code task; `#admin-reviews`/`#admin-code-tasks` text channels are fallback only |
| Code delivery | **Teams only** (Outlook removed entirely). Executors: manual → browser extension → scrape. Graph API: stub/out of scope (needs school IT) |
| Extension | MV3 Chromium + Firefox variants; fills Teams chat, admin presses Send; optional auto-send via dashboard (opt-in). Never sends by itself unless auto-send explicitly enabled |
| Hosting | Single always-on local machine first (watchdog-restartable); active–passive multi-node via DB lease is Phase 2 (`alpha-bot-leader`) |
| Watermark rule | Synthetic SAIs are watermarked for humans, but **OCR must never use watermark presence/absence as a real-vs-fake signal** — real SAIs have no watermark and must not be treated as fake for that |
| Synthetic boundary | Near-1:1 *layout* allowed for OCR testing, but generated docs stay visibly marked `SYNTHETIC` — not passable as real invoices |

## 3. Architecture & repo map

```
src/alpha_bot/
  main.py            Bot entrypoint; cogs; startup recovery (on first on_ready); lease guard
  config.py          Typed .env config
  db.py / repo.py    SQLite schema (+forum_thread_id migration), repository, leader lease
  state.py           Verification state machine
  discord_log.py     Auto-created hidden #alpha-logs channel + batched log handler
  local_api.py       127.0.0.1 API + dashboard page for the extension (opt-in)
  cogs/onboarding.py Join->DM/thread, upload intake, alpha!setup + auto_setup, lockout enforcement
  cogs/review.py     Review embed/buttons, Edit modal (5 fields max!), Reject-with-reason picker, Retake flow
  cogs/code_tasks.py Teams code generation/tasks, Mark Sent/Reissue/Cancel/Scrape, code checking
  cogs/cleanup.py    30-day retention deletions, stale-pending expiry (daily loop)
  cogs/forum.py      Admin forum posts + stage title/tag updates (best-effort)
  ocr/preprocess.py  Pillow variants: base/equalize/thresholds/sharpen/median/upscale/deskew/quarter-turns
  ocr/extract.py     Engines (tesseract/rapid/ocrs/paddle/vlm), label-anchored + compact spaceless
                     matching, ensemble merge, auto-corrections, email domain snap
  ocr/validate.py    Field validators, domain whitelist, email↔number soft cross-check
  ocr/quality.py     Photo metrics (sharpness/brightness/receipt occlusion) + 🟢/🟡/🔴 routing
  providers/         CodeTaskPayload + manual/extension/scrape Teams executors (Teams only)
  leader*.py         Phase-2 lease + watchdog supervisor (spawns bot only while lease held)
extension/           MV3 extension: api.js (chrome/browser wrapper), background.js (poll/Discord
                     fallback), content/discord.js (payload capture + auto Mark Sent),
                     content/teams.js (fill + send detection + optional auto-send),
                     options.html/js (dashboard), manifest.json (Chromium),
                     manifest.firefox.json (Firefox event-page background)
scripts/             setup_server.py (provisioning), generate_synthetic_sai.py,
                     run_synthetic_eval.py, watchdog ps1/systemd samples
tests/               55 unit tests (repo, OCR extraction/quality, forum, local API, cleanup posts…)
docs/SETUP.md        Full setup/ops guide · PLAN.md = design · this file = session state
test-data/           Generated synthetic datasets (git-ignored, regenerable)
.env                   Local secrets/config (git-ignored): token present, guild/role/channel IDs set
```

Key entry points: `uv run --extra rapid alpha-bot` (bot), `alpha-bot-leader`
(multi-node), `uv run python scripts/setup_server.py` (provisioning).

## 4. Live Discord state

- **App:** Alpha Bot, ID `1582242751380983923`. Privileged intents enabled
  (Server Members + Message Content). Token was revealed by the user after MFA
  and pasted into local `.env` (verified present, 72 chars — not recorded here).
- **Server:** Alpha Bot, ID `1582023314535219345` (created via Edge UI, private/invite-only).
- **Roles:** Unverified `1582306021068509285`, Verified `1582306022528258131`,
  bot managed role `1582305421094293525` (position 3, above both — required for overwrites).
- **Channels:** `#verify-here` `1582306024600240208`, `#admin-reviews` `1582306026206527609`
  (fallback, now unused by default), `#admin-code-tasks` `1582306028660203562` (fallback),
  `#audit-log` `1582306030803746921`, forum `#verification-status` `1582311596707938407`,
  hidden `#alpha-logs` (+ category `…36643436`, channel `…55419375622` — see `.env` for audit/log IDs).
- `.env` has `FORUM_CHANNEL_ID` set and `REVIEW_CHANNEL_ID`/`TASK_CHANNEL_ID` **blank**
  (provisioning cleared them when the forum succeeded — expected warning on startup).
- Bot role thread permissions (Create Public Threads, Manage Threads, Send Messages
  in Threads) were enabled by the user in Server Settings after the bot couldn't
  grant them to its own managed role (403).

## 5. Feature status

**Working & live-tested (§8):** join lockout + auto-DM, Start button → private
thread, SAI upload, OCR (RapidOCR; Tesseract not installed on this machine),
admin-assisted review in forum, Edit modal, Approve, code task in forum thread,
Mark Sent, code reply → Verified role, auto-setup on startup (lockout re-apply +
embed post-if-missing + DM existing unverified), hidden `#alpha-logs`,
30-day retention cleanup, startup recovery (reattach views, create missing
code tasks/forum posts).

**Reason flows (new):** `🚫 Reject with reason` and `📸 Request clearer photo`
open a reason picker dropdown (Blurry / Top cropped / Receipt covering / Wrong
document / Glare / Can't read / Looks edited / Other→modal). Reject → state
`rejected`, reason DM'd to student. Retake → state back to `awaiting_sai`,
reason posted in the student thread (+DM fallback), forum title → `📥 Uploaded`,
next upload reuses the **same** forum post with a fresh review message.

**Interaction safety:** every button/modal handler defers first (Discord's 3s
interaction window) — a live bug where slow DB/API work before responding caused
`10062 Unknown interaction` and lost a code task (recovery now recreates it).

**Extension:** Chromium + Firefox MV3. Discord-side captures task payload on
Open-Teams click, Teams-side fills new-chat compose (incl. Chat-nav fix), admin
presses Send, extension detects the sent bubble and auto-clicks Mark Sent in
Discord (or POSTs the local API). Dashboard (options page) lists pending tasks
from the local API, per-task "Send via Teams now", and an **Auto-send** toggle:
background poller (30s alarm) opens Teams, fills, and clicks Send itself.
Auto-send live proof is still pending (§9).

## 6. OCR approach & benchmarks (synthetic ground truth)

Pipeline: normalize → clean pass → rescue variants (equalize/thresholds/sharpen/
median/upscale/deskews/quarter-turns) → second engine → **per-field ensemble
merge** → auto-corrections (digit confusions `O→0…`, email domain snap) →
validators → routing. Compact (space-insensitive) label matching handles
RapidOCR's spaceless tokens (`STUDENTNAME:`, `PROGRAM/YEARLEVEL:`).
Identity labels only count in the top 40% of the page (kills the
"STUDENT NAME AND SIGNATURE" caption false-positive).

**204-case synthetic eval (68 + 136, RapidOCR):** wrong documents **42/42**
bounced; dirty routes correct 156/162 (96%) after the branch-evidence fix —
only extreme Gaussian blur (radius 6) still bounces. Field recovery ~65–73%
overall (higher on standard/assisted cases; expected-unusable cases recover 0 by design).

**Engine shootout (20-case subset, exact field hits /102, lower time = better):**

| Engine | Field hits | Time | Verdict |
|---|---|---|---|
| RapidOCR (+Tesseract ensemble) | 62 | 1,460s | **Production** |
| PaddleOCR official | 52 | 2,036s | Not adopted (opt-in `OCR_ENGINE=paddle`) |
| ocrs (Rust/RTen) | 35 | 410s | Fast but weaker; opt-in experimental |
| Qwen2.5-VL-3B (VLM) | 31/54 fields on its 9-case subset (vs RapidOCR 28) | ~3 min/img CPU | **Rescue-only** — wins on blur/rotation/perspective; union with RapidOCR = 37/54 |

Production returns to: Tesseract → RapidOCR ensemble; VLM (llama.cpp in prod,
§9 of PLAN) only as rescue candidate for 🔴/unrecoverable photos, behind
SAI-structure checks + validators + admin approval (it hallucinated 2 fields on
a school-ID wrong-doc, so never standalone).

## 7. Synthetic data

- Generator: `scripts/generate_synthetic_sai.py` (`--scale N`, `--seed-offset N`, `--prune`).
  Near-1:1 proportional layout vs the user's reference scan, fully variable fake
  values (amounts/courses/dates per student), diagonal `SYNTHETIC` watermark.
- Datasets are **git-ignored** (`test-data/`): main 68 cases, extra 136 cases,
  each with `manifest.json` ground truth + contact sheets.
- User deleted the two unrealistic small-receipt cases (`dirty_034/035`:
  `receipt_logo`/`receipt_fields`); those specs were removed from the generator.
  Realistic receipt cases remain: unflipped ~⅓, unflipped ~½, flipped-behind, flipped-up.
- Dirty transforms include: blur levels, dark/very-dark, glare, blinding glare
  (center + top), half-sun/half-shadow, shadow, low-res, JPEG artifacts, noise,
  warm/cool/green/magenta casts, faded, vivid, grayscale, sepia, rotations
  (±5/8/12°, 90°, 180°), perspective, stretches, moiré, vignette, crops,
  receipt覆盖 variants. Wrong docs: ID cards, receipts, portal screenshot,
  blank page, class schedule, handwritten note, enrollment form, library card, social post.
- **Watermark rule:** never let OCR/verdicts key on watermark presence/absence.

## 8. Live E2E tests performed (Edge UI, owner account as student+admin)

1. **Cycle 1 (VFY-M6K96J, clean synthetic):** upload → STANDARD review (**pre-forum**, in `#admin-reviews`) → Approve hit the 3s interaction-expiry bug (fixed by defer-first + recovery) → recovery created forum post + code task → Mark Sent → code reply → **Verified** (role granted, forum title `🎉 Verified` after rename rate-limit retry). One orphan duplicate forum post (`🔍 In Review — VFY-M6K96J`) from the crashed recovery attempt still exists — delete it in the UI.
2. **Cycle 2 (VFY-BKRCR1, blur_r3 synthetic):** upload → assisted forum review → **Request clearer photo** with reason *Blurry* (picker → stamp + `📥 Uploaded` title + reason in student thread) → re-upload clean → new review landed in `#audit-log` fallback (forum-reuse gate bug, since fixed) → Edit (email → user's school email) → Approve → task in forum thread → manual Mark Sent → code reply → **Verified**.
3. **Cycle 3 (VFY-WD1MJQ, clean synthetic):** upload → forum review → Edit (email → user's school email) → Approve → task in same post → **Teams deep link** (`/l/chat/0/0?users=…&message=…`, discovered by user) prefilled the message in the user's **self-notes chat only** → user pressed Send (message visible 6:02 PM) → manual Mark Sent (extension auto-mark did **not** fire) → code reply → **Verified**.

## 9. Deep-link migration + auto-delete posts (completed after compaction)

Done and unit-tested (55 tests pass; `node --check` clean; Ruff clean):

1. `extension/content/teams.js`: deep-link parsing from `location.search` and
   the SPA hash (`/v2/#/l/chat/0/0?users=…&message=…`); `adoptPrefilled()`
   detects a Teams-prefilled `Alpha verification code:` compose box, adopts
   its text/id, sets filled flags, and skips To-field driving. Auto-send then
   clicks Send on the prefilled box. Legacy `#alpha-task=` + storage flows kept.
2. `extension/background.js` poller + `extension/options.js` dashboard now
   build `/l/chat/0/0?users=…&message=…` deep links (and store the payload in
   `pendingTasks` before opening, as a redirect-stripping fallback).
3. `CodeTaskPayload.teams_url()` unit tests (`tests/test_cleanup_posts.py`),
   incl. `/v2` base stripping.
4. **Auto-delete posts** (`POST_RETENTION_DAYS`, default 30, `0` = keep):
   retention now deletes review + code-task messages in text channels *and*
   threads; terminal verifications' whole forum post is deleted
   (`forum_thread_id` cleared). Daily/startup sweep enumerates active +
   archived forum posts (`ForumChannel.archived_threads()` — note it is a
   method/async-iterator, not a property) and deletes orphan/duplicate
   posts: non-canonical thread for a terminal record, no DB record past
   retention, or a lower-stage duplicate when the preferred sibling post
   (DB-canonical, else most-advanced title) is already Verified/Rejected.
   **Live-proven:** on restart the sweep deleted the orphan
   `🔍 In Review — VFY-M6K96J` duplicate (`auto-deleted forum post …
   (duplicate)` in bot log; gone from the forum UI). Note test resets delete
   DB rows, so cycle 1/2 posts are record-less orphans kept until 30d by
   design. Pure decision logic: `post_deletion_reason()` in cleanup.py.

**Still pending — auto-send live proof (cycle 4):** user reloads extension +
ticks Auto-send in dashboard → reset cycle (§11) → upload → Edit email →
Approve → poller (≤30s) opens Teams deep link to self-notes, extension
auto-Sends → title `📩 Code Sent` with no human press → code reply →
`🎉 Verified`. Until then auto-send is implemented-but-unproven live;
deep-link prefill + human Send is proven (cycle 3). The orphan
`🔍 In Review — VFY-M6K96J` duplicate was auto-deleted by the startup
sweep (see item 4 above).

**Known limitations:** scrape executor (Playwright) implemented but not live-tested
against a real tenant; extension live fill/auto-mark unproven (selectors + storage
timing on new Teams UI); forum title renames are rate-limited by Discord
(~2/10 min/thread — handler retries automatically, confirmations can lag minutes);
bot shell sessions die at the 30-min tool timeout — restart with `uv run --extra rapid alpha-bot`.

## 10. Hard-won bug lessons

- Discord interactions must be answered/deferred within **3 seconds** — defer first, always.
- Modals allow **≤5 components** (Edit modal dropped the Branch field for this).
- `ForumChannel.create_thread` returns `ThreadWithMessage` (use `.thread`), and the
  creation API is `guild.create_forum(...)` (not `create_forum_channel`); forum tags capped at 5.
- `Thread.edit()` takes **`applied_tags=`**, not `tags=` — the wrong kwarg raised
  `TypeError` swallowed at debug level, so NO forum tag was ever applied until
  fixed (`applied_tags` at creation + one combined name/tag edit + startup
  `sync_forum_post_tags()` repair pass; live-proven on the 3 Verified posts).
  `ForumChannel.archived_threads` is also a method returning an async iterator,
  not a property. Rejected has no tag (5-tag cap) — title-only 🚫.
- Channel overwrites containing permission bits the bot itself lacks → **403** whole-call failures.
- `discord.py` `create_role`/`PermissionOverwrite` take keyword-only/strict names
  (`create_public_threads`, not `create_threads`).
- Startup recovery must run at **first `on_ready`** (cache populated), not `setup_hook`.
- RapidOCR drops spaces → compact label matching; signature caption is a false label source.
- `uv run` **removes extras not requested** — always pass all needed `--extra` flags.
- Wrap/verify secrets locally only; never print tokens/codes in chat (test codes appeared in UI snapshots — treat as throwaway).

## 11. Resume checklist (next session)

```powershell
cd C:\Users\ascen\Documents\alpha-bot
git status --short            # expect the 6 uncommitted files in §9; review with git diff
uv sync --extra dev --extra rapid
uv run --extra dev --extra rapid pytest -q
# 1) finish deep-link migration (§9 items 1-3), node --check extension/*.js extension/content/*.js
# 2) user reloads extension in Edge + ticks Auto-send in its dashboard (API http://127.0.0.1:8765)
# 3) restart bot with local API on:
$env:LOCAL_API_ENABLED="true"; uv run --extra rapid alpha-bot
# 4) reset a cycle: swap Verified->Unverified role + delete the user's verification rows
#    (pattern: scripts/setup_server.py shows the API style; ad-hoc bot-API script worked)
# 5) E2E: #verify-here Start -> thread upload synthetic -> forum Edit (school email) -> Approve
#    -> watch poller auto-send to self-notes -> code reply in thread -> title 🎉 Verified
# 6) cleanup: close agent tabs, stop bot, delete orphan 🔍 In Review — VFY-M6K96J post,
#    final pytest/ruff/node checks, commit + push
```

Eval/data commands:
`uv run python scripts/generate_synthetic_sai.py [--scale 2 --seed-offset 5000] [--prune]`
· `uv run python scripts/run_synthetic_eval.py --root test-data/synthetic`

## 12. User constraints & preferences (learned)

- No external APIs for Teams/school mail (no Graph without school IT; user tried APIs before) —
  bot + manual/extension labor in the browser is the intended path. Agent API probing
  (Discord REST scripts, curl) annoyed the user — prefer **browser UI** for live tests.
- Teams testing: **self-notes chat only** (message yourself), never real classmates.
- Dirty phone photos are the norm and acceptable input — don't bounce students for camera quality.
- Keep the bot local-first, small footprint, `uv`-portable; avoid cloud OCR.
- Tab hygiene: **one working tab, reused; close tabs when done** instead of piling up.
- Unattended execution preferred; ask only when a credential/MFA gate truly blocks.
- Docs matter: `PLAN.md` (design) + `docs/SETUP.md` (ops) are the source of truth going forward.
