# ADR 0027: The owner routes each post on the review page: direct, or the Telegram hand-over group

Status: accepted (2026-11-29)

## Context

Facebook is published by the API (`mode: live`). The owner wants a second way out for any post: send it to a Telegram
group where the people who post for Dhaka Kacchi save the video, copy the caption and post it by hand. The choice is
per post and made where approval already happens, the review page (ADR 0025). Assisted mode (ADR 0011, 0019) already
hands TikTok and LinkedIn to the owner's private chat, once per post, but it is per platform, not per post.

## Decision

- **The route rides in the frozen snapshot as `delivery: telegram`.** The review page shows, under each waiting post
  whose platform can go both ways, a switch *🚀 Publish directly / 📨 Telegram group* (radio buttons in the page's one
  form, no script), plus a second big button *Approve all, every one to the Telegram group*. The choice is applied in
  `review_drafts` just before `approve` freezes the content (`with_route`), so there is still one approval path.
  `platform` removes a `telegram` delivery; it never changes `direct`/`native` otherwise.
- **Only the owner can choose it.** `delivery_problems(..., owner=True)` (only `approve` passes it) accepts
  `telegram`; the API and the Sheet refuse it as before (`DELIVERIES` is unchanged, so `/v1/spec` and the guides'
  choices do not change, and pinned clients are unaffected). It is also refused when the platform cannot hand over.
- **`RoutedPublisher`** (`adapters/platforms/handover.py`) wraps a platform's normal publisher when a group is set up:
  `prepare`/`find_live` go to the group when the snapshot says `telegram`, `publish` follows the handle's `kind`, and
  `validate` always uses the platform's own rules (the person posts on that platform). `RoutedNativePublisher` keeps
  native scheduling for platforms that have it. The planner needs no change: `for_delivery` already removes the native
  window for anything but `native`. Application code asks `isinstance(publisher, HandOver)`; it never names a platform.
- **`GroupHandover`** sends, at the slot, into the platform's forum topic: the video (or the album) alone, then the card
  as a reply: caption in a `<pre>` box (one tap copies it), other text to copy (title, description, tags), settings,
  numbered steps, and buttons *📋 Copy caption* (Telegram's copy button, captions up to 256 characters), *↗ Open
  <platform>* (Threads and X open with the text already written) and *✅ I posted it*. Long cards are split over
  messages; the buttons sit on the last. Like ADR 0019, a card is recorded in `alerts_sent` (`assist:<tenant>:<variant>`)
  only after Telegram accepted it, `find_live` answers from that, and a Telegram outage is `Retryable`. The variant
  becomes `published` with external id `assisted:<variant>`.
- **Assisted platforms go to the group too** once it exists (`handover_only() is True`, no switch shown). Alerts and
  the digest stay in the owner's private chat.
- **"✅ I posted it"** is a callback button. The `group_buttons` sensor (every 10 s, inside the tick, no job) reads
  Telegram's updates, records who and when in `publishing.handover_cards` (new table, migration 0011), redraws the card
  for everybody as *✅ Posted by <name> · 18:34* with *↩️ Not posted yet*, answers the tap, and only then tells Telegram
  to forget the update, so a failure means it is handled on the next tick. It never changes the variant's state. The
  review page shows the same *Posted by* chip.
- **Setup is a command** (`make telegram-group`): it finds the group in the bot's updates (following
  `migrate_to_chat_id` when switching Topics on gave the group a new id), checks the bot's admin rights, creates one
  topic per platform that is not `off`, pins a how-to message, and saves `group_chat_id`, `group_topics` and
  `group_welcome_id` in `dk.json` `telegram`. `make telegram-group-test` sends a sample card to every topic.
  `check-setup` FAILs when the group cannot be reached (handovers would fail) and WARNs when the bot is no admin.

## Consequences and limits

- **Removing the group does not silently publish.** A post frozen with `telegram` whose platform can no longer hand over
  fails in `prepare` with a plain reason. (A post already prepared for the group when the group disappears would reach
  the direct publisher with a group handle; that is treated as an uncertain outcome and goes through reconcile. Rare:
  the window is the prepare lead.)
- **Polling, not a webhook.** A webhook would make the button instant but needs a public route and breaks
  `make telegram-chat` (`getUpdates` is refused while a webhook is set). Polling every 10 seconds fits ADR 0001. The
  poller confirms every update it reads, so on the server `make telegram-chat` sees nothing; it is run on the Mac.
- **Anyone in the group can tap the buttons.** The group is the team that posts; callbacks from other chats are ignored.
- **"Published" means "handed over".** The ✅ tap is the human record; nothing checks the platform.
- Telegram's 50 MB bot limit applies as in ADR 0019 (a download link instead, or the Drive folder).
