"""The Telegram hand-over group (ADR 0027): a post the owner routed to the group arrives there at
its slot, in its platform's topic, ready to be posted by hand in under a minute.

What one post looks like in the group:

1. the video (or the images) on its own, so a long-press saves it to the phone;
2. right under it, as a reply, the card: the caption in a box that copies with one tap, any other
   text to copy (a title), the settings to pick, numbered steps, and buttons:
   [📋 Copy caption] (one tap, short captions only) [↗ Open <platform>] and [✅ I posted it].
3. Tapping ✅ turns the card into "✅ Posted by <name> · 18:34" for everybody in the group (with
   an undo), so two people never post the same thing twice.

`RoutedPublisher` makes a platform choose per post: its normal publisher, or this hand-over, as
the frozen snapshot's `delivery` says. A card is sent once per post (`SentLog`), like ADR 0019.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any, Protocol
from urllib.parse import quote

from dk_publishing.adapters.media.public import PublicMedia
from dk_publishing.adapters.notify.telegram import Buttons, TopicSpec
from dk_publishing.adapters.platforms.assisted import (
    ATTACH_LIMIT,
    LINK_HOURS,
    PHOTO_LIMIT,
    VIDEO_SUFFIXES,
    SentLog,
)
from dk_publishing.application.ports import (
    ButtonPress,
    Handle,
    HandoverCard,
    HandoverCards,
    NativeScheduler,
    NotifyError,
    Publisher,
)
from dk_publishing.domain.capabilities import Capabilities
from dk_publishing.domain.errors import Rejected, Retryable
from dk_publishing.domain.publishing import (
    ASSISTED_PREFIX,
    LivePost,
    Rendition,
    VariantSnapshot,
    Violation,
)
from dk_publishing.domain.timezones import utc_to_berlin

HANDOVER = "telegram"  # the `delivery` value that routes a post here
KIND = "group-handover"  # marks a handle made here
MAX_MESSAGE = 3900  # Telegram allows 4096; room for the "posted by" line added later
MAX_BLOCK = 3500  # one copy box at most this many characters (the rest is cut, and said so)
COPY_BUTTON = 256  # Telegram's limit for a one-tap copy button
SKIP = frozenset({"format", "caption", "media", "delivery"})
COPY_FIELDS = ("title", "body", "description", "tags", "first_comment")  # also shown in copy boxes
LINE = "┄" * 14
NUMBERS = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣")

# Telegram's six topic colours
BLUE, YELLOW, VIOLET, GREEN, ROSE, RED = 7322096, 16766590, 13338331, 9367192, 16749490, 16478047


@dataclass(frozen=True, slots=True)
class Style:
    emoji: str
    label: str
    app: str  # opens the platform's app or composer on a phone
    color: int
    intent: str = ""  # a web composer that takes the text in its address (prefilled post)


STYLES: dict[str, Style] = {
    "facebook": Style("📘", "Facebook", "https://business.facebook.com/latest/composer", BLUE),
    "instagram": Style("📸", "Instagram", "https://www.instagram.com/", ROSE),
    "threads": Style(
        "🧵", "Threads", "https://www.threads.com/", VIOLET,
        intent="https://www.threads.com/intent/post?text=",
    ),
    "youtube": Style("▶️", "YouTube", "https://studio.youtube.com/", RED),
    "tiktok": Style("🎵", "TikTok", "https://www.tiktok.com/upload", GREEN),
    "linkedin": Style("💼", "LinkedIn", "https://www.linkedin.com/feed/?shareActive=true", BLUE),
    "x": Style("✖️", "X", "https://x.com/compose/post", YELLOW,
               intent="https://x.com/intent/post?text="),
    "pinterest": Style("📌", "Pinterest", "https://www.pinterest.com/pin-creation-tool/", RED),
    "reddit": Style("👽", "Reddit", "https://www.reddit.com/submit", RED),
}  # fmt: skip


def style_for(platform: str) -> Style:
    return STYLES.get(platform) or Style("📣", platform.capitalize(), "", YELLOW)


def topic_specs(platforms: Sequence[str]) -> list[TopicSpec]:
    """One forum topic per platform, in the given order."""
    return [
        TopicSpec(p, f"{style_for(p).emoji} {style_for(p).label}", style_for(p).color)
        for p in platforms
    ]


WELCOME = (
    "👋 <b>This is where posts come to be posted by hand.</b>\n\n"
    "Each platform has its own topic. At a post's time its video and a card arrive there:\n"
    "1️⃣ <b>Save</b> the video: long-press it, then Save to Gallery (images: Save)\n"
    "2️⃣ <b>Copy</b> the caption: tap the grey box (or the 📋 button)\n"
    "3️⃣ <b>Open</b> the app with the ↗ button, add the video, paste, post\n"
    "4️⃣ Tap <b>✅ I posted it</b>, so everybody sees it is done\n\n"
    "Posted something by mistake as done? Tap ↩️ on the card to undo.\n"
    "<i>The owner chooses on the review page which posts come here.</i>"
)


class GroupChat(Protocol):
    """What the hand-over needs from the Telegram group (`TelegramGroup` in production)."""

    chat_id: str
    topics: dict[str, int]

    def send_text(
        self,
        html: str,
        *,
        thread: int | None = None,
        buttons: Buttons | None = None,
        reply_to: int | None = None,
    ) -> int: ...

    def send_video(self, path: str, caption: str, *, thread: int | None = None) -> int: ...

    def send_photos(
        self, paths: Sequence[str], caption: str, *, thread: int | None = None
    ) -> int: ...

    def edit(self, message_id: int, html: str, buttons: Buttons | None) -> None: ...

    def updates(self) -> list[dict[str, Any]]: ...

    def forget(self, update_id: int) -> None: ...

    def answer(self, query_id: str, text: str) -> None: ...


class Rules(Protocol):
    label: str

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]: ...

    def settings(self, snapshot: VariantSnapshot) -> list[str]: ...


class OptionRules:
    """For a platform that is normally published directly: its own rules, and the post's options
    shown as plain settings lines."""

    def __init__(self, label: str, validate: Callable[[VariantSnapshot], list[Violation]]) -> None:
        self.label = label
        self._validate = validate

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]:
        return self._validate(snapshot)

    def settings(self, snapshot: VariantSnapshot) -> list[str]:
        lines = []
        for key, value in snapshot.content.items():
            if key in SKIP or key in COPY_FIELDS or value in (None, "", [], {}):
                continue
            lines.append(f"{key.replace('_', ' ').capitalize()}: {_words(value)}")
        return lines


def _words(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list | tuple):
        return ", ".join(_words(v) for v in value)
    return str(value)


def _local(moment: datetime) -> str:
    return f"{utc_to_berlin(moment):%H:%M · %a %d %b}"


def _box(label: str, text: str) -> str:
    cut = len(text) > MAX_BLOCK
    shown = text[:MAX_BLOCK] if cut else text
    more = "\n<i>(cut here: too long for one Telegram message)</i>" if cut else ""
    return f"<b>{escape(label)}</b> <i>· tap the box to copy</i>\n<pre>{escape(shown)}</pre>{more}"


@dataclass(frozen=True, slots=True)
class Card:
    parts: tuple[str, ...]  # the card's text, in pieces that may be split over messages
    buttons: tuple[tuple[Mapping[str, Any], ...], ...]


def card_for(
    snapshot: VariantSnapshot,
    rules: Rules,
    *,
    media: str,  # "video" | "images" | "none" | "link" | "missing"
    link: str | None = None,
    name: str = "",
) -> Card:
    style = style_for(snapshot.platform)
    c = snapshot.content
    fmt = str(c.get("format") or "")
    caption = str(c.get("caption") or "").strip()
    head = (
        f"{style.emoji} <b>{escape(style.label.upper())}</b>"
        f"{' · ' + escape(fmt) if fmt else ''}\n"
        f"🕒 <b>Post now</b> · slot {_local(snapshot.publish_at)}"
    )
    parts = [head]
    if caption:
        parts.append(_box("Caption", caption))
    for key in COPY_FIELDS:
        value = c.get(key)
        if value not in (None, "", [], {}):
            parts.append(_box(key.replace("_", " ").capitalize(), _words(value)))
    settings = rules.settings(snapshot)
    if settings:
        parts.append("⚙️ <b>Settings</b>\n" + "\n".join(f"• {escape(s)}" for s in settings))
    steps = {
        "video": "Save the video above (long-press, then Save to Gallery)",
        "images": "Save the images above, in their order",
        "link": f"Download the video (too big for Telegram, link valid {LINK_HOURS} h):\n"
        f"{escape(link or '')}",
        "missing": f"Take <i>{escape(name)}</i> from the Drive media folder (too big for Telegram)",
    }
    how = []
    if media in steps:
        how.append(steps[media])
    if caption:
        how.append("Copy the caption")
    how.append(f"Open {escape(style.label)}, {'add it, ' if media != 'none' else ''}paste, post")
    how.append("Tap ✅ below")
    parts.append(f"{LINE}\n" + "\n".join(f"{NUMBERS[i]} {s}" for i, s in enumerate(how)))
    first: list[Mapping[str, Any]] = []
    if caption and len(caption) <= COPY_BUTTON:
        first.append({"text": "📋 Copy caption", "copy_text": {"text": caption}})
    app = style.app
    if style.intent and caption and len(quote(caption)) < 1500:
        app = style.intent + quote(caption)
    if app:
        first.append({"text": f"↗ Open {style.label}", "url": app})
    rows: list[tuple[Mapping[str, Any], ...]] = []
    if first:
        rows.append(tuple(first))
    rows.append(({"text": "✅ I posted it", "callback_data": f"posted:{snapshot.variant_id}"},))
    return Card(tuple(parts), tuple(rows))


def pack(parts: Sequence[str], limit: int = MAX_MESSAGE) -> list[str]:
    """Put the card's pieces into as few messages as fit."""
    messages: list[str] = []
    for part in parts:
        if messages and len(messages[-1]) + 2 + len(part) <= limit:
            messages[-1] += "\n\n" + part
        else:
            messages.append(part)
    return messages


def posted_html(card: HandoverCard) -> tuple[str, list[list[dict[str, str]]]]:
    """How a card looks after a tap: done (with who and when, and an undo) or waiting again."""
    if card.posted_at is None:
        rows = [[{"text": "✅ I posted it", "callback_data": f"posted:{card.variant_id}"}]]
        return card.html, rows
    who = escape(card.posted_by or "someone")
    done = f"✅ <b>Posted by {who}</b> · {utc_to_berlin(card.posted_at):%H:%M %d %b}"
    rows = [[{"text": "↩️ Not posted yet", "callback_data": f"undo:{card.variant_id}"}]]
    return f"{done}\n{LINE}\n{card.html}", rows


class GroupHandover:
    """Publishes by handing the post to the group. `published` here means "handed over"."""

    def __init__(
        self,
        *,
        rules: Rules,
        capabilities: Capabilities,
        group: GroupChat,
        sent: SentLog,
        cards: HandoverCards,
        public: PublicMedia | None = None,
        only: bool = False,
    ) -> None:
        self._rules, self._capabilities, self._group = rules, capabilities, group
        self._sent, self._cards, self._public, self._only = sent, cards, public, only

    @property
    def capabilities(self) -> Capabilities:
        return self._capabilities

    def handover_only(self) -> bool:
        return self._only

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]:
        return self._rules.validate(snapshot)

    def prepare(self, snapshot: VariantSnapshot, media: Sequence[Rendition]) -> Handle:
        """Check the files and draw the card now; nothing is sent until `publish`."""
        paths = [m.path for m in media]
        names = [str(m.get("name") or "") for m in snapshot.content.get("media") or []]
        if names and not paths:
            raise Rejected("the media files were not downloaded, so there is nothing to hand over")
        for path in paths:
            if not os.path.isfile(path):
                raise Rejected(f"{os.path.basename(path)} is missing, so it cannot be sent")
        video = bool(paths) and paths[0].lower().endswith(VIDEO_SUFFIXES)
        if paths and not video:
            for path in paths:
                if os.path.getsize(path) > PHOTO_LIMIT:
                    raise Rejected(f"{os.path.basename(path)} is over Telegram's 10 MB photo limit")
        size = os.path.getsize(paths[0]) if paths else 0
        link = None
        kind = "none"
        if video and size > ATTACH_LIMIT:
            link = self._public.expose(media[0]) if self._public else None
            kind = "link" if link else "missing"
        elif paths:
            kind = "video" if video else "images"
        name = names[0] if names else (os.path.basename(paths[0]) if paths else "")
        card = card_for(snapshot, self._rules, media=kind, link=link, name=name)
        return {
            "kind": KIND,
            "tenant_id": snapshot.tenant_id,
            "variant_id": snapshot.variant_id,
            "platform": snapshot.platform,
            "files": paths if kind in ("video", "images") else [],
            "media": kind,
            "messages": pack(card.parts),
            "buttons": [list(row) for row in card.buttons],
            "label": f"{style_for(snapshot.platform).emoji} {_local(snapshot.publish_at)}",
        }

    def publish(self, handle: Handle) -> LivePost:
        variant, tenant = str(handle.get("variant_id") or ""), str(handle.get("tenant_id") or "")
        messages = [str(m) for m in handle.get("messages") or []]
        if handle.get("kind") != KIND or not variant or not messages:
            raise Rejected("this prepared post is missing what it needs to be handed over")
        platform = str(handle.get("platform") or "")
        thread = self._group.topics.get(platform)
        files = [str(f) for f in handle.get("files") or []]
        label = escape(str(handle.get("label") or ""))
        try:
            reply_to = None
            if files and handle.get("media") == "video":
                reply_to = self._group.send_video(files[0], f"🎬 {label}", thread=thread)
            elif files:
                reply_to = self._group.send_photos(files, f"🖼 {label}", thread=thread)
            for text in messages[:-1]:
                reply_to = self._group.send_text(text, thread=thread, reply_to=reply_to)
            last = self._group.send_text(
                messages[-1], thread=thread, reply_to=reply_to, buttons=handle.get("buttons")
            )
        except NotifyError as exc:
            # Nothing reached the platform; at worst part of a card arrives twice.
            raise Retryable(f"could not send the card to the Telegram group: {exc}") from None
        self._sent.mark_sent(f"assist:{tenant}:{variant}")
        self._cards.record(
            HandoverCard(
                tenant_id=tenant,
                variant_id=variant,
                platform=platform,
                chat_id=self._group.chat_id,
                message_id=last,
                thread_id=thread,
                html=messages[-1],
                sent_at=datetime.now(UTC),
            )
        )
        return LivePost(f"{ASSISTED_PREFIX}{variant}", None)

    def find_live(self, snapshot: VariantSnapshot, handle: Handle | None) -> LivePost | None:
        if self._sent.was_sent(f"assist:{snapshot.tenant_id}:{snapshot.variant_id}"):
            return LivePost(f"{ASSISTED_PREFIX}{snapshot.variant_id}", None)
        return None


def _handover(snapshot: VariantSnapshot) -> bool:
    return snapshot.content.get("delivery") == HANDOVER


def _as_direct(snapshot: VariantSnapshot) -> VariantSnapshot:
    content = {k: v for k, v in snapshot.content.items() if k != "delivery"}
    return replace(snapshot, content=content)


class RoutedPublisher:
    """A platform that can go either way, per post: its own publisher, or the group."""

    def __init__(self, direct: Publisher, group: GroupHandover) -> None:
        self._direct, self._group = direct, group

    @property
    def capabilities(self) -> Capabilities:
        return self._direct.capabilities

    def handover_only(self) -> bool:
        return False

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]:
        # The person posts it on the same platform, so the platform's own rules apply either way.
        return self._direct.validate(_as_direct(snapshot) if _handover(snapshot) else snapshot)

    def prepare(self, snapshot: VariantSnapshot, media: Sequence[Rendition]) -> Handle:
        if _handover(snapshot):
            return self._group.prepare(snapshot, media)
        return self._direct.prepare(snapshot, media)

    def publish(self, handle: Handle) -> LivePost:
        if handle.get("kind") == KIND:
            return self._group.publish(handle)
        return self._direct.publish(handle)

    def find_live(self, snapshot: VariantSnapshot, handle: Handle | None) -> LivePost | None:
        if _handover(snapshot):
            return self._group.find_live(snapshot, handle)
        return self._direct.find_live(snapshot, handle)


class RoutedNativePublisher(RoutedPublisher):
    """The same, for a platform that can also hold posts (native scheduling stays direct)."""

    def __init__(self, direct: Publisher, group: GroupHandover) -> None:
        super().__init__(direct, group)
        if not isinstance(direct, NativeScheduler):
            raise TypeError("the direct publisher cannot hold posts")
        self._native: NativeScheduler = direct

    def schedule(
        self, snapshot: VariantSnapshot, media: Sequence[Rendition], at: datetime
    ) -> Handle:
        return self._native.schedule(snapshot, media, at)

    def cancel(self, handle: Handle) -> None:
        self._native.cancel(handle)


def routed(direct: Publisher, group: GroupHandover) -> Publisher:
    if isinstance(direct, NativeScheduler):
        return RoutedNativePublisher(direct, group)
    return RoutedPublisher(direct, group)


class GroupDesk:
    """The group's buttons: reads taps and redraws cards (the `GroupButtons` port)."""

    def __init__(self, group: GroupChat) -> None:
        self._group = group

    def presses(self) -> list[ButtonPress]:
        found = []
        for update in self._group.updates():
            query = update.get("callback_query") or {}
            data = str(query.get("data") or "")
            chat = str(((query.get("message") or {}).get("chat") or {}).get("id") or "")
            action, _, variant = data.partition(":")
            if not query or chat != self._group.chat_id or action not in ("posted", "undo"):
                if query.get("id"):
                    self._group.answer(str(query["id"]), "This button does nothing here.")
                found.append(ButtonPress(int(update["update_id"]), "", "ignore", "", ""))
                continue
            person = query.get("from") or {}
            who = " ".join(
                str(person.get(k)) for k in ("first_name", "last_name") if person.get(k)
            ) or str(person.get("username") or "someone")
            found.append(
                ButtonPress(int(update["update_id"]), str(query.get("id")), action, variant, who)
            )
        return found

    def confirm(self, update_id: int) -> None:
        self._group.forget(update_id)

    def answer(self, query_id: str, text: str) -> None:
        if query_id:
            self._group.answer(query_id, text)

    def redraw(self, card: HandoverCard) -> None:
        html, rows = posted_html(card)
        self._group.edit(card.message_id, html, rows)


def sample_card(platform: str) -> Card:
    """A card with made-up content, to show the group what a hand-over looks like."""
    snapshot = VariantSnapshot(
        variant_id="sample",
        tenant_id="dk",
        platform=platform,
        account_id="sample",
        publish_at=datetime.now(UTC) + timedelta(minutes=1),
        content={
            "format": "reel",
            "caption": "Friday kacchi is back 🔥 Slow-cooked for 6 hours. Tag who you'd share it "
            "with. #DhakaKacchi #Berlin #Biryani",
        },
    )
    rules = OptionRules(style_for(platform).label, lambda _: [])
    card = card_for(snapshot, rules, media="none")
    head = "🧪 <b>Sample card</b> (nothing to post)\n\n"
    return Card((head + card.parts[0], *card.parts[1:]), card.buttons)
