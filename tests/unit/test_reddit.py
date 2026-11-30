"""Reddit is handed to a person on Telegram: its rules, reminders and card."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.support import CAPS, T0
from tests.support.fake_telegram import FakeNotifier
from tests.support.fake_tiktok import MemoryLog

from dk_publishing.adapters.platforms.reddit import build_reddit, subreddit_name
from dk_publishing.domain.publishing import ASSISTED_PREFIX, Rendition, VariantSnapshot

GOOD = {"title": "I run a small kacchi kitchen in Berlin", "subreddit": "r/berlin"}


def snap(**content: Any) -> VariantSnapshot:
    merged = {**GOOD, "media": [], **content}
    return VariantSnapshot("v1", "dk", "reddit", "acct", T0, merged)


def build(notifier: FakeNotifier | None = None) -> Any:
    return build_reddit(CAPS, notifier or FakeNotifier(), MemoryLog())


def media(*names: str) -> list[dict[str, str]]:
    return [{"name": n} for n in names]


@pytest.mark.parametrize(
    ("override", "field", "words"),
    [
        ({"title": ""}, "title", "needs a title"),
        ({"title": "x" * 301}, "title", "allows 300"),
        ({"subreddit": ""}, "subreddit", "Name the subreddit"),
        ({"subreddit": "r/a"}, "subreddit", "must look like"),
        ({"subreddit": "r/ber lin"}, "subreddit", "must look like"),
        ({"body": "x" * 10001}, "body", "limit is 10000"),
        ({"flair": "x" * 65}, "flair", "over 64"),
        ({"media": media("a.jpg", "b.jpg")}, "media", "exactly one"),
        ({"media": media("a.mov")}, "media", "not an image"),
        ({"format": "text", "media": media("a.jpg")}, "media", "no media"),
        ({"format": "image"}, "media", "needs its media"),
        ({"format": "video", "media": media("a.jpg")}, "media", "not a video"),
        ({"format": "image", "media": media("a.jpg"), "body": "hello"}, "body", "title only"),
    ],
)
def test_bad_rows_are_explained(override: dict[str, Any], field: str, words: str) -> None:
    problems = build().validate(snap(**override))
    assert any(p.field == field and words in p.message for p in problems), problems


@pytest.mark.parametrize(
    "content",
    [
        {},
        {"format": "text", "body": "Hi, ask me about dum cooking."},
        {"subreddit": "berlin"},  # the Sheet's list has no r/ prefix
        {"format": "image", "media": media("a.GIF")},
        {"format": "video", "media": media("a.mp4")},
        {"flair": "Food"},
    ],
)
def test_good_rows_pass(content: dict[str, Any]) -> None:
    assert build().validate(snap(**content)) == []


def test_subreddit_names_are_normalised() -> None:
    assert subreddit_name("berlin") == "r/berlin"
    assert subreddit_name(" r/Berlin ") == "r/Berlin"
    assert subreddit_name("r/") is None and subreddit_name("u/berlin") is None


def test_the_card_carries_the_reminders_and_the_subreddit(tmp_path: Path) -> None:
    telegram = FakeNotifier()
    publisher = build(telegram)
    handle = publisher.prepare(snap(subreddit="berlin", flair="Food"), [])
    card = handle["card"]
    assert "Subreddit: r/berlin" in card and "Flair: Food" in card
    assert (
        "Post as yourself and say you run the kitchen" in card
        and "No link in the first post" in card
    )
    live = publisher.publish(handle)
    assert live.external_id == f"{ASSISTED_PREFIX}v1" and len(telegram.sent) == 1


def test_a_picture_is_sent_after_the_card(tmp_path: Path) -> None:
    pic = tmp_path / "a.jpg"
    pic.write_bytes(b"x" * 10)
    telegram = FakeNotifier()
    publisher = build(telegram)
    publisher.publish(
        publisher.prepare(
            snap(format="image", media=media("a.jpg")), [Rendition("original", str(pic), "sha")]
        )
    )
    assert telegram.photos == [(["a.jpg"], "🖼 a.jpg")]
