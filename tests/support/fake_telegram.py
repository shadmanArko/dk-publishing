"""A Telegram that records what it was sent, and can be told to fail."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from dk_publishing.application.ports import HandoverCard, NotifyError


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.videos: list[tuple[str, str]] = []  # (file name, caption)
        self.photos: list[tuple[list[str], str]] = []  # (file names, caption)
        self.down = False

    def send(self, text: str) -> None:
        if self.down:
            raise NotifyError("could not reach Telegram (ConnectError)")
        self.sent.append(text)

    def send_video(self, path: str, caption: str) -> None:
        if self.down:
            raise NotifyError("could not reach Telegram (ConnectError)")
        self.videos.append((path.rsplit("/", 1)[-1], caption))

    def send_photos(self, paths: Sequence[str], caption: str) -> None:
        if self.down:
            raise NotifyError("could not reach Telegram (ConnectError)")
        self.photos.append(([p.rsplit("/", 1)[-1] for p in paths], caption))


class FakeGroup:
    """The Telegram hand-over group: records messages, hands out message ids, replays taps."""

    def __init__(self, topics: dict[str, int] | None = None) -> None:
        self.chat_id = "-1001"
        self.topics: dict[str, int] = dict(topics or {})
        self.messages: list[dict[str, Any]] = []  # every message, in order
        self.edits: list[tuple[int, str, Any]] = []
        self.answers: list[tuple[str, str]] = []
        self.pending: list[dict[str, Any]] = []  # updates not forgotten yet
        self.down = False

    def _add(self, **message: Any) -> int:
        if self.down:
            raise NotifyError("could not reach Telegram (ConnectError)")
        message_id = 100 + len(self.messages)
        self.messages.append({"id": message_id, **message})
        return message_id

    def send_text(
        self,
        html: str,
        *,
        thread: int | None = None,
        buttons: Any = None,
        reply_to: int | None = None,
    ) -> int:
        return self._add(kind="text", html=html, thread=thread, buttons=buttons, reply_to=reply_to)

    def send_video(self, path: str, caption: str, *, thread: int | None = None) -> int:
        return self._add(kind="video", file=path.rsplit("/", 1)[-1], caption=caption, thread=thread)

    def send_photos(self, paths: Sequence[str], caption: str, *, thread: int | None = None) -> int:
        files = [p.rsplit("/", 1)[-1] for p in paths]
        return self._add(kind="photos", files=files, caption=caption, thread=thread)

    def edit(self, message_id: int, html: str, buttons: Any) -> None:
        if self.down:
            raise NotifyError("could not reach Telegram (ConnectError)")
        self.edits.append((message_id, html, buttons))

    def tap(self, data: str, who: str = "Rahim", chat: str | None = None) -> None:
        update_id = 500 + len(self.pending) + len(self.answers)
        self.pending.append(
            {
                "update_id": update_id,
                "callback_query": {
                    "id": f"q{update_id}",
                    "data": data,
                    "from": {"first_name": who},
                    "message": {"chat": {"id": int(chat or self.chat_id)}},
                },
            }
        )

    def updates(self) -> list[dict[str, Any]]:
        if self.down:
            raise NotifyError("could not reach Telegram (ConnectError)")
        return list(self.pending)

    def forget(self, update_id: int) -> None:
        self.pending = [u for u in self.pending if u["update_id"] > update_id]

    def answer(self, query_id: str, text: str) -> None:
        self.answers.append((query_id, text))


class MemoryCards:
    """`HandoverCards` in memory."""

    def __init__(self) -> None:
        self.cards: dict[str, HandoverCard] = {}

    def record(self, card: HandoverCard) -> None:
        self.cards[card.variant_id] = card

    def get(self, tenant_id: str, variant_id: str) -> HandoverCard | None:
        return self.cards.get(variant_id)

    def set_posted(
        self, tenant_id: str, variant_id: str, by: str | None, at: datetime | None
    ) -> HandoverCard | None:
        card = self.cards.get(variant_id)
        if card is None:
            return None
        self.cards[variant_id] = replace(card, posted_by=by, posted_at=at)
        return self.cards[variant_id]

    def posted(self, tenant_id: str, variant_ids: list[str]) -> dict[str, HandoverCard]:
        return {v: c for v, c in self.cards.items() if v in variant_ids}
