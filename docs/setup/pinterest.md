# Pinterest

Pinterest works in **assisted mode**: at the scheduled time the server sends the pin to the **Telegram
hand-over group** (the Pinterest topic): the title, description, board, tags and link ready to copy, and
the picture or video attached. Someone opens Pinterest, creates the pin, pastes the text and taps
**I posted it**. The Sheet shows the row as **sent to you**, with no link.

It is assisted because no Pinterest API access is set up, and this project runs on no paid services.

## Set up (about 5 minutes)
1. **Telegram and the hand-over group must work** ([telegram.md](telegram.md), [telegram-group.md](telegram-group.md)).
2. In `dk.json`, fill `pinterest.handle` with your Pinterest name. It is only a label.
3. In `deploy/platforms.production.yaml`, `pinterest` must say `mode: assisted` (it does as shipped).
4. Ship it, create the account entry and the Sheet tab, make the group's topic and check:
   ```bash
   make deploy-secrets          # also creates the account for every platform in dk.json
   make sheet-init
   make telegram-group
   make check-setup
   ```
5. Make your boards on Pinterest once, by hand (for example "Kacchi Biryani Berlin", "Dum and slow cooking").

## Post
1. Put one picture (JPG or PNG, 2:3 vertical works best) or one video (MP4, M4V or MOV, 9:16) in the Drive media folder.
2. On the **Pinterest** tab add a row for the `post_key`: `enabled` ticked, your account, `format`, `title` (up to 100
   characters), `board`, the `caption` (the description, up to 500), and optionally `link` (https) and `tags`
   (comma-separated, up to 10).
3. At the time, Telegram sends the card and then the file. Open Pinterest, create the pin, paste, post.

What works (Pinterest's own analysis, no sample size given): short videos get the most clicks, longer step-by-step
videos get more saves; the finished dish, shot at about 45 degrees, with a short readable title on it. Plan festive
ideas 4 to 8 weeks ahead: people save early. The description limit is set to 500 characters to be safe (Pinterest's
pages say 500 or 800).
