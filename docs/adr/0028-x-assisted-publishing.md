# ADR 0028: X is published in assisted mode

Status: accepted (2026-11-29)

## Decision

X (Twitter) works like LinkedIn and TikTok (ADR 0019): `mode: assisted`. At the slot, a card with the
caption and the media goes to the Telegram hand-over group (ADR 0027), to the X topic. A person posts it
on X and taps "I posted it". Platform key `x`, Sheet tab `X`.

Rules, checked when a post is created: caption up to 280 characters; a text-only post is allowed; formats
`text`, `image` (1 to 4 images: jpg, jpeg, png, gif) and `video` (exactly 1 file: mp4 or mov). The card
reminds the poster to keep links out of the post. There are no per-post options.

## Why not the X API

Posting through the API needs a paid developer plan, and this project runs at no cost to the owner. A
hand-over costs nothing and keeps a person in the loop for the platform where wording matters most.
If a paid plan is ever chosen, the adapter is swapped and nothing else changes.

## Consequences
- New adapter `adapters/platforms/x.py` (a copy of the LinkedIn pattern), wired in `assisted_build.py`.
- `config/platforms.yaml` rehearses `x` in `dry_run`; the server's `deploy/platforms.production.yaml` sets `assisted`.
- `dk.json` gets an `x.handle` label; `make check-setup` reports it.
- A topic for X is made in the Telegram group by `make telegram-group`.
