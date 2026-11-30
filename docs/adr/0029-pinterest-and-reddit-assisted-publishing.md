# ADR 0029: Pinterest and Reddit are published in assisted mode

Status: accepted (2026-11-30)

## Decision

Pinterest and Reddit work like X, LinkedIn and TikTok (ADR 0019, 0028): `mode: assisted`. At the slot a card with
the text and the media goes to the Telegram hand-over group (ADR 0027), to the platform's topic. A person posts
it by hand and taps "I posted it". Platform keys `pinterest` and `reddit`, Sheet tabs `Pinterest` and `Reddit`.

**Pinterest** rules, checked when a post is created: formats `image` (one jpg, jpeg or png) and `video` (one mp4,
m4v or mov); `title` required, up to 100 characters; `board` required; `caption` is the description, up to 500
characters (Pinterest's pages say 500 or 800, so the safe number); optional `link` (a full https address) and
`tags` (comma-separated, at most 10). A pin always has its file.

**Reddit** rules: formats `text`, `image` (one jpg, jpeg, png or gif) and `video` (one mp4); `title` required, up to
300; `subreddit` required and shaped like `r/name` (the `r/` is optional); optional `flair`; `body` up to 10,000
characters, text posts only (a picture or video post carries a title only). There is no link format. Every card says:
post as yourself and say you run the kitchen; no link in the first post; never the same text in several subreddits.

## Why

Neither platform is connected to an API (no access, and no paid services here). Reddit in particular rewards people
and removes brand posts, so a person must post it from their own account. The research behind the rules is in
`dk-intelligence` `docs/research/REDDIT_PINTEREST_CHANNELS.md`.

## Consequences
- New adapters `adapters/platforms/pinterest.py` and `reddit.py`, wired in `assisted_build.py`, with guides, facts and
  `dk.json` handles.
- The Reddit Sheet tab changes: `post_type` is replaced by `format` and a `body` column is added (the tab was never
  used). A Pinterest tab is added.
- `config/platforms.yaml` rehearses both in `dry_run`; the server's `deploy/platforms.production.yaml` sets `assisted`.
- The hand-over card shows `body` as a copy box (new in `COPY_FIELDS`); other fields appear in the card's settings.
- `make deploy-secrets` creates an account for every platform that has a handle in `dk.json`; no separate
  `dk account sync` is needed.
