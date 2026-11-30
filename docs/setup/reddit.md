# Reddit

Reddit works in **assisted mode**: at the scheduled time the server sends the post to the **Telegram
hand-over group** (the Reddit topic): the title and text ready to copy, the subreddit and flair named, and the
picture or video attached. You post it **from your own account** and tap **I posted it**.

Reddit rewards people, not brands. A brand account with a link is removed. So the card always says:
post as yourself and say you run the kitchen; no link in the first post; never the same text in several subreddits.

## Set up (about 5 minutes)
1. **Telegram and the hand-over group must work** ([telegram.md](telegram.md), [telegram-group.md](telegram-group.md)).
2. In `dk.json`, fill `reddit.handle` with your Reddit user name. It is only a label.
3. In `deploy/platforms.production.yaml`, `reddit` must say `mode: assisted` (it does as shipped).
4. Ship it, create the account entry and the Sheet tab, make the group's topic and check:
   ```bash
   make deploy-secrets          # also creates the account for every platform in dk.json
   make sheet-init
   make telegram-group
   make check-setup
   ```
5. **Before the first post:** read the subreddit's rules yourself (for r/berlin: https://www.reddit.com/r/berlin/about/rules)
   and ask its moderators for permission. A third-party summary says promotion there needs moderator permission.

## Post
1. On the **Reddit** tab add a row: `enabled` ticked, your account, `format` (`text`, `image` or `video`),
   `subreddit` (with or without `r/`), `title` (up to 300), `body` (text posts only, up to 10,000) and optionally `flair`.
   Pictures and videos (one file, in the Drive media folder) carry a title only.
2. At the time, Telegram sends the card (and the file). Open Reddit, post it from your account, tap ✅.

One post a week at most, and only when there is something to say. Research: `dk-intelligence`
`docs/research/REDDIT_PINTEREST_CHANNELS.md`.
