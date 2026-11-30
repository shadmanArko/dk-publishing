"""Pinterest is handed to a person on Telegram: its rules and its card."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.support import CAPS, T0
from tests.support.fake_telegram import FakeNotifier
from tests.support.fake_tiktok import MemoryLog

from dk_publishing.adapters.platforms.pinterest import build_pinterest, tag_list
from dk_publishing.domain.errors import Rejected
from dk_publishing.domain.publishing import ASSISTED_PREFIX, Rendition, VariantSnapshot

GOOD = {
    "title": "Kacchi biryani in Berlin",
    "board": "Kacchi Biryani Berlin",
    "caption": "Slow-cooked, delivered in Berlin.",
}


def snap(**content: Any) -> VariantSnapshot:
    merged = {**GOOD, "media": [{"name": "a.jpg"}], **content}
    return VariantSnapshot("v1", "dk", "pinterest", "acct", T0, merged)


def build(notifier: FakeNotifier | None = None) -> Any:
    return build_pinterest(CAPS, notifier or FakeNotifier(), MemoryLog())


def media(*names: str) -> list[dict[str, str]]:
    return [{"name": n} for n in names]


@pytest.mark.parametrize(
    ("override", "field", "words"),
    [
        ({"title": ""}, "title", "needs a title"),
        ({"title": "x" * 101}, "title", "allows 100"),
        ({"caption": "x" * 501}, "caption", "limit here is 500"),
        ({"board": ""}, "board", "Name the board"),
        ({"link": "http://example.com"}, "link", "https://"),
        ({"link": "order now"}, "link", "https://"),
        ({"tags": ",".join(f"t{i}" for i in range(11))}, "tags", "at most 10"),
        ({"media": []}, "media", "needs its picture or video"),
        ({"media": media("a.jpg", "b.jpg")}, "media", "exactly one"),
        ({"media": media("a.gif")}, "media", "not an image"),
        ({"format": "video", "media": media("a.jpg")}, "media", "not a video"),
        ({"format": "image", "media": media("a.mp4")}, "media", "not a image"),
    ],
)
def test_bad_rows_are_explained(override: dict[str, Any], field: str, words: str) -> None:
    problems = build().validate(snap(**override))
    assert any(p.field == field and words in p.message for p in problems), problems


@pytest.mark.parametrize(
    "content",
    [
        {},
        {"format": "image", "media": media("a.PNG")},
        {"format": "video", "media": media("a.mp4")},
        {"media": media("a.m4v")},
        {"link": "https://order.example.com/saturday", "tags": "kacchi, biryani, berlin"},
        {"tags": [f"t{i}" for i in range(10)]},
        {"caption": ""},
    ],
)
def test_good_rows_pass(content: dict[str, Any]) -> None:
    assert build().validate(snap(**content)) == []


def test_tags_may_be_text_or_a_list_and_blanks_are_dropped() -> None:
    assert tag_list("a, b,, c ") == ["a", "b", "c"]
    assert tag_list(["a", " ", "b"]) == ["a", "b"]
    assert tag_list(None) == []


def test_the_card_names_board_link_tags_and_title(tmp_path: Path) -> None:
    pic = tmp_path / "a.jpg"
    pic.write_bytes(b"x" * 10)
    telegram = FakeNotifier()
    publisher = build(telegram)
    handle = publisher.prepare(
        snap(link="https://example.com/o", tags="kacchi, berlin"),
        [Rendition("original", str(pic), "sha")],
    )
    card = handle["card"]
    assert "Board: Kacchi Biryani Berlin" in card and "Link: https://example.com/o" in card
    assert "Topic tags: kacchi, berlin" in card and "Title: Kacchi biryani in Berlin" in card
    live = publisher.publish(handle)
    assert live.external_id == f"{ASSISTED_PREFIX}v1" and len(telegram.photos) == 1


def test_a_pin_without_its_file_cannot_be_handed_over() -> None:
    with pytest.raises(Rejected):
        build().prepare(snap(), [])
