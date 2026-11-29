# X (Twitter)

X works in **assisted mode**: at the scheduled time the server sends the post to the **Telegram hand-over
group** (the X topic): the caption ready to copy, and the images or the video attached. Someone opens X, starts
a post, adds the files, pastes the caption and taps Post, then taps **I posted it**. The Sheet shows the row as
**sent to you**, with no link.

It is assisted because posting through the X API needs a paid plan.

## Set up (about 5 minutes)
1. **Telegram and the hand-over group must work** ([telegram.md](telegram.md), [telegram-group.md](telegram-group.md)).
2. In `dk.json`, fill `x.handle` with your @name. It is only a label.
3. In `deploy/platforms.production.yaml`, `x` must say `mode: assisted` (it does as shipped).
4. Create the account entry, add the Sheet's X tab, make the group's X topic and check:
   ```bash
   uv run --env-file .env dk account sync --name "Your Business"
   make sheet-init
   make telegram-group
   make check-setup
   ```

## Post
1. Put the images (JPG, PNG or GIF, up to 4) or one video (MP4 or MOV) in the Drive media folder, or none for a
   text post.
2. On the **X** tab add a row for the `post_key`: `enabled` ticked, your account, and the caption (up to 280
   characters).
3. At the time, Telegram sends the card (caption to tap-copy) and then the files. Open X, add them, paste the
   caption and post.

Keep links out of the post: X shows posts with links to fewer people; put the link in the profile.
Images over 10 MB cannot be attached on Telegram.
