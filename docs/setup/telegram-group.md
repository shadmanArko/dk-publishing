# The Telegram hand-over group

A Telegram group where posts arrive to be **posted by hand**. On the review page you choose, for each
post, **🚀 Publish directly** (the system posts it, as before) or **📨 Telegram group**. A post sent
to the group arrives there at its time, in its platform's own topic, ready to post in under a minute.
Background and trade-offs: ADR 0027.

It uses the same bot as your alerts (`docs/setup/telegram.md`); do that page first.

## What arrives in the group

Each platform has its own topic (📘 Facebook, 📸 Instagram, 🧵 Threads, ▶️ YouTube, 🎵 TikTok,
💼 LinkedIn), so whoever posts Instagram only opens the Instagram topic. At the post's time:

1. **The video** (or the images) on its own. Long-press it, then *Save to Gallery*.
2. **The card**, as a reply to the video:
   - the caption in a grey box: **tap the box and it is copied**;
   - a title or description in their own boxes when the platform has them (YouTube);
   - the settings to choose in the app (who can view, comments, ...);
   - numbered steps;
   - buttons: **📋 Copy caption** (one tap, for captions up to 256 characters), **↗ Open
     Instagram** (opens the app or its composer; for Threads the post is already written), and
     **✅ I posted it**.
3. Tap **✅ I posted it** when it is live. The card changes for everybody to
   *✅ Posted by Rahim · 18:34* (within about 10 seconds), so nobody posts it twice. A mistaken tap is
   undone with **↩️ Not posted yet**. The review page shows the same *Posted by* line.

A video over Telegram's 50 MB limit is not attached; the card has a download link instead (valid
24 hours), or says to take it from the Drive folder when the server has no public links.

## Set it up (once, about 5 minutes)

1. In Telegram, **create a group**, e.g. *DK Posting*, and add the people who will post.
2. Open the group's settings and switch **Topics** on. Do this before adding the bot: turning topics
   on gives the group a new id.
3. **Add your bot** to the group (the one from `docs/setup/telegram.md`) and make it an **admin**
   with at least *Manage topics* and *Pin messages*.
4. In the group, send `/start` (so the bot sees the group).
5. On your Mac, in this repository:
   ```bash
   make telegram-group       # finds the group, makes one topic per platform, pins a how-to
   make telegram-group-test  # a sample card in every topic: try the buttons
   ```
   `make telegram-group` writes `group_chat_id` and `group_topics` into `dk.json` (`telegram`). It
   is safe to run again: it only adds what is missing (for example a topic for a new platform).
6. Ship it to the server and check:
   ```bash
   make deploy-secrets
   make check-setup          # shows "telegram group '<name>': 6 topic(s)"
   ```

From then on the review page shows the **🚀 Publish directly / 📨 Telegram group** switch on every
post waiting for you, and a second big button, *Approve all, every one to the Telegram group*.

## Good to know

- **Alerts stay private.** Failure alerts and the morning digest still go to your own chat
  (`telegram.chat_id`); only hand-overs go to the group.
- **TikTok, LinkedIn, X, Pinterest and Reddit** (handed over anyway, `mode: assisted`) go to the group too once it is set
  up, instead of your private chat. They show *📨 Telegram group* without a switch.
- **"Published" means "handed over"** for these posts: the system cannot see whether a person posted
  it. The Sheet says *sent to you*; the ✅ tap is the human's record.
- **Who can tap:** anyone in the group. Keep the group to the people who post for Dhaka Kacchi.
- **Remove the group:** clear `group_chat_id` in `dk.json` and `make deploy-secrets`. Posts already
  approved for the group then fail with a clear reason (approve them again as direct).
- **Something wrong?** `make check-setup` says whether the bot can still reach the group. If the
  group was recreated, empty `group_chat_id` and `group_topics` and run `make telegram-group` again.
