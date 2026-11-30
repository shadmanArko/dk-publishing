# Handoff: continue work on dk-publishing

Updated 2026-11-29 (after the Telegram hand-over group, ADR 0027). Read this first, then `CLAUDE.md`
(project rules, read automatically), **`docs/CHANGE-MAP.md`** (what to touch for each kind of change),
`docs/architecture.md` and `docs/adr/`. Nothing here contains a secret. Never ask the owner to paste tokens or keys
into chat; tell them to edit files or use their own terminal.

Start the new session in: `/Users/shadman.arko/Documents/Work_DoNotTouch/Dhaka Kacchi/dk-publishing`
(git branch `main` at `ae819bb`: PR #7 Telegram hand-over group and PR #8 clock fix, both merged and deployed;
migration `0011_handover_cards.sql` is the latest, applied on the server; `make check` is green: 1404 tests, 97%).

**Working across repos?** The combined handoff for this repo and dk-intelligence (its agents use this API and MCP
endpoint) is `docs/SESSION_HANDOFF.md` in the private dk-intelligence repo.

## The project in one paragraph
`dk-publishing` is a business-agnostic social publishing pipeline for Dhaka Kacchi (a food business, Berlin):
Google Sheet + Drive folder (input) and an HTTP API (for other software) -> Postgres -> Dagster -> platform adapters.
It runs on the owner's Contabo VPS (`13.140.191.102`, shared with their live ordering system). It never posts twice
(compare-and-set + intent log + reconcile). All secrets live in ONE local file `~/.config/dk-publishing/dk.json`
(+ `google-key.json`); only `DATABASE_URL` and `DK_CONFIG_FILE` are environment variables.

## Where things stand (2026-11-29, 22:00 Berlin)
| Area | State |
| --- | --- |
| Facebook, Instagram, Threads, YouTube | `live` (server's `deploy/platforms.production.yaml`), verified with real posts |
| TikTok, LinkedIn | `assisted`: handed to people on Telegram at the slot. Since ADR 0027 they go to the **hand-over group**, not the owner's private chat. TikTok direct posting is built for the sandbox review only (low odds of approval) |
| X | `assisted` (ADR 0028, branch `feat/x-assisted`): text, up to 4 images or 1 video, 280 characters, handed to the group on Telegram. Needs the owner's deploy steps in the PR before it is live |
| Pinterest, Reddit | `assisted` (ADR 0029, branch `feat/pinterest-reddit`): Pinterest = one picture or video with title, board, link, tags; Reddit = text, picture or video, posted by the owner as themself (no link in a first post). Handed to the group on Telegram. Need the owner's deploy steps in the PR before they are live |
| **Telegram hand-over group (ADR 0027)** | **live since 2026-11-29.** Group "DK Posting Group", 6 forum topics (one per platform), pinned how-to, bot `@dk_publish_reporter_bot` is admin. On the review page each waiting agent post has a switch *Publish directly / Telegram group* (+ "approve all to the group"). At the slot: video, then a card (tap-to-copy caption, copy button, "Open <platform>", "✅ I posted it"); the `group_buttons` sensor (10 s) records who posted and redraws the card. Sample cards tested; **no real post has gone through it yet**. Setup: `docs/setup/telegram-group.md` |
| Daily review page (ADR 0025, 0026) | **live** (`review page: on` in check-setup): signed link in the 08:00 digest, or admin email/password sign-in |
| Schedule | **Nothing published since 13 Nov** (60 the week of 9 Nov). 25 posts approved for **1 Dec (15) and 2 Dec (10)**; nothing approved after that. The 324 agent drafts whose slots had passed (20 Oct to 29 Nov, never approved) were rejected on 2026-11-29 at the owner's request (actor `owner-cleanup`, through `review_drafts`). 1 human draft with a future slot (probably the stray `DK-TT-DEMO` TikTok row on 1 Dec) |
| HTTP API, MCP, webhooks, batches (ADR 0020-0024) | live at `https://publish.dhakakacchi.com` |
| Calendar approval (ADR 0022), media retention (ADR 0021), run monitoring | live |
| Secrets | the Mac's `~/.config/dk-publishing/dk.json` was synced from the server on 2026-11-29 (Threads token, valid to 26 Jan 2027). The server renews tokens in place, so **`make deploy-secrets` overwrites newer server tokens with the Mac's copy**: compare first (see "Deploy and operate") |
| Server disk | 32% used (31 of 96 GB). ~26 GB of old Docker images: do NOT prune without asking (may be the ordering system's) |
| Tests | 1404 passed, 97% coverage. The 10 tests that broke when the real date passed the test clock (T0 = 2026-11-14) were fixed in PR #8: never compare a database `now()` with the application clock |

## What the owner can do now (so you can answer questions)
- **Post from the Sheet:** Drive file -> Posts row -> one row per platform tab -> tick `ready` (guide 01). These are
  always published directly (no Telegram switch for Sheet posts yet).
- **Software posts:** key (`dk api key-create NAME --right draft`, owner's terminal only) -> upload -> validate -> create
  draft -> owner approves on the review page or in the Calendar tab (guide 02). Platform-specific fields go inside `options`.
- **Route a post to the Telegram group:** only on the review page, at approval. Agents cannot ask for it.
- **Calendar tab** shows every post (human and agent) sorted by date with `source`, `by`, `note`.

## Open items (in my suggested order)
1. **Schedule after 2 Dec is empty.** Ask the owner whether agents should produce more drafts, or for a posts file to
   import (`scripts/import_posting_plan.py`; Sheets write quota 60/min, the importer paces it). Also ask why nothing
   went out 14-30 Nov (drafts not approved?), without assuming.
2. **First real post through the Telegram group.** On 1-2 Dec, if the owner routes one: check the video and card land in
   the right topic, copy and "Open" work, and ✅ turns into "Posted by ..." (daemon logs: `group_buttons`).
3. **Owner to-dos:** untick `ready` on the stray `DK-TT-DEMO` Sheet row (1 Dec, TikTok); switch the TikTok account back
   to public; delete old test posts on platforms.
4. **Telegram group follow-ups (offered, not built):** a `telegram` option in the Sheet's `delivery` column for the
   owner's own posts; a pinned "today's board" message in the group; "posted by" written back to the Sheet.
5. **Which new platform?** X / Reddit: wait for the answer.
6. **Performance report** (views/likes/reach by platform, format, time): offered, unanswered.
7. Not built: editing a post in place (cancel and resubmit today), per-key rate limiting on the HTTP API (MCP has one),
   token vault, X/Reddit adapters. Instagram reel `rupload` returns 500 for this app (workaround: `video_url`).
8. Optional: let the owner decide about `docker image prune` (26 GB) if disk climbs again.

## Decisions on record (do not re-litigate)
- **Approval stays in two places:** the owner's own Sheet posts via `ready` (Posts tab); agent posts via Calendar ticks. The owner
  declined a Calendar-only approval for their own posts. Revisit only if someone else starts typing rows.
- API posts never appear in the Posts/platform tabs (the sync never edits or cancels them); the Calendar is the single view of everything.
- Per-platform filter views on the Calendar were chosen over mirrored read-only per-platform tabs (not yet built; offered).

## Deploy and operate
- Server details are in the git-ignored `deploy/server.conf`. `make check` before every commit (see the pitfall below).
  `make deploy` ships code (and runs the config check and the build-cache prune); `make deploy-secrets` ships dk.json
  and **overwrites the server's copy**, including tokens the server renewed itself. Before it, compare the two copies by
  key name only (never print values) and copy newer server tokens to the Mac first. To add a single setting, patch the
  server's file in place instead (how the Telegram group settings were added on 2026-11-29).
  `make sheet-init` after any change to `config/sheet.yaml` (adds headers, re-applies formatting and checkboxes, never clears data).
  `make guides` after editing a guide (needs Chrome).
- Dagster UI: `ssh -L 3000:localhost:3000 root@13.140.191.102`, then http://localhost:3000.
- Server stack folder `/srv/dk/app/deploy`: `docker compose -f compose.prod.yaml --env-file .env ...`; services postgres, migrate,
  daemon, webserver, api, media (Caddy), backup. Compose project name must stay `dk-publishing`.
- Read-only health check (what I ran today): posts by status and what is due via
  `... exec -T postgres psql -U postgres -d dk_publishing -c "select ..."` on `publishing.variants` / `publishing.posts` /
  `publishing.variant_events`; Dagster failures via `DagsterInstance.get().get_run_records(RunsFilter(statuses=[...]))` inside the
  `webserver` container; alerts in `publishing.alerts_sent`; disk with `df -h /` and `docker system df`.
- Stuck Dagster run after a deploy (should now self-heal): `DagsterInstance.get().report_run_failed(run)` in the webserver container.
- Preview the media cleanup: `dk media purge --dry-run` (in the `api` container).
- The live ordering system's Caddy (`/opt/dhaka-kacchi/dhaka_kacchi_ai_harness/deploy/Caddyfile`) owns 80/443 and proxies `media.` and
  `publish.dhakakacchi.com` to `dk-media:80`. Always back it up, `caddy validate`, then reload.

## Rules learned the hard way (also in CLAUDE.md)
- Migrations are forward-only: never edit an applied one (`0011_handover_cards.sql` is the latest, applied on the server). Every unique key must include `tenant_id` (a test enforces it).
- Never run `down -v` or anything that resets a database holding live tokens/publish state.
- Do NOT add `from __future__ import annotations` to Dagster `jobs.py`/`sensors.py` or the API `app.py`.
- Platform names appear only in `adapters/platforms/`, `config/` (a test enforces this).
- A call that may have reached a platform is `UnknownOutcome`, never `Retryable`.
- Sheets API: write only changed cells, `valueInputOption=RAW`; 60 writes/min quota; an unticked checkbox reads back as `FALSE`.
- **Never `values.clear` a checkbox column** (it removes the boxes): the Calendar rewrite clears system columns one by one and writes FALSE into `approve`/`reject`.
- **Do not chain `make check | tail && git commit`**: the pipe hides a failing check (I committed red once and had to amend). Check the exit code.
- Platform-specific API fields live under `options`; a test proves every example the API hands out is accepted.
- `dk.json` was once wiped by a stale editor window: tell the owner to close the editor after saving.
- Deploys can catch a Dagster run mid-start; monitoring now fails it, but glance at open runs after a deploy.
- Tests run on a fixed fake clock (T0 = 2026-11-14). A database `DEFAULT now()` compared with an application-clock time
  breaks tests once the real date passes T0: write such timestamps from the application clock (PR #8).
- The `group_buttons` sensor reads the bot's updates on the server, so `make telegram-chat` / `make telegram-group`
  discovery only works from the Mac (and only before the server has consumed the updates).

## Working with the owner
- They dictate by voice (messages are long and rambling). Give short, concrete, numbered steps; show exact commands in their own
  code block; say which machine a command runs on (their Mac vs the server over SSH).
- Their terminal turns a typed `@` in pasted commands into a full-width `＠` sometimes: prefer `curl -T file` over `--data-binary @file`.
  The shell is zsh (use `read -rs "KEY?Prompt: "`, not bash's `read -s -p`). They never paste keys in chat; keys are created in their terminal.
- Ask before big work ("human in the loop"); they say "yes, run it" / "deploy it" for production actions, and that approval is per action.
- Never raise the German legal-notice (Impressum) topic.
- The auto-mode safety classifier may block production actions or risky deletes. When denied, do not work around it: explain, and let
  the owner run it or allow it.
