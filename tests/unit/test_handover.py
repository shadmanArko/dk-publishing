"""The Telegram hand-over group (ADR 0027): the card, the routing, and the "I posted it" button."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.support import CAPS, NATIVE_CAPS, T0, FakeClock
from tests.support.fake_telegram import FakeGroup, MemoryCards
from tests.support.fake_tiktok import MemoryLog

from dk_publishing.adapters.platforms.handover import (
    COPY_BUTTON,
    KIND,
    GroupDesk,
    GroupHandover,
    OptionRules,
    RoutedNativePublisher,
    RoutedPublisher,
    card_for,
    pack,
    posted_html,
    routed,
    sample_card,
    topic_specs,
)
from dk_publishing.adapters.platforms.tiktok import TikTokRules
from dk_publishing.application.ports import HandOver, HandoverCard, NativeScheduler
from dk_publishing.application.use_cases.group_buttons import handle_buttons
from dk_publishing.domain.errors import Rejected, Retryable
from dk_publishing.domain.publishing import LivePost, Rendition, VariantSnapshot, Violation

VID = "6f1c2a3b-0000-4000-8000-000000000001"


def snap(platform: str = "instagram", **content: Any) -> VariantSnapshot:
    base = {"format": "reel", "caption": "Kacchi <b>Friday</b> #DhakaKacchi"}
    return VariantSnapshot(VID, "dk", platform, "acc", T0, {**base, **content})


def rules() -> OptionRules:
    return OptionRules("Instagram", lambda _: [])


def rendition(tmp_path: Path, name: str = "reel.mp4", size: int = 1000) -> Rendition:
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return Rendition(profile="original", path=str(path), sha256="c")


class Direct:
    """A platform's normal publisher, recording what reached it."""

    capabilities = CAPS

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.validated: list[VariantSnapshot] = []

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]:
        self.validated.append(snapshot)
        return []

    def prepare(self, snapshot: VariantSnapshot, media: Any) -> dict[str, Any]:
        self.calls.append("prepare")
        return {"container": "C1"}

    def publish(self, handle: Any) -> LivePost:
        self.calls.append("publish")
        return LivePost("P1", None)

    def find_live(self, snapshot: VariantSnapshot, handle: Any) -> LivePost | None:
        self.calls.append("find_live")
        return None


class NativeDirect(Direct):
    capabilities = NATIVE_CAPS

    def schedule(self, snapshot: VariantSnapshot, media: Any, at: Any) -> dict[str, Any]:
        self.calls.append("schedule")
        return {"scheduled": "S1"}

    def cancel(self, handle: Any) -> None:
        self.calls.append("cancel")


def handover(
    group: FakeGroup, cards: MemoryCards | None = None, sent: MemoryLog | None = None, **kw: Any
) -> GroupHandover:
    return GroupHandover(
        rules=kw.pop("rules", rules()),
        capabilities=CAPS,
        group=group,
        sent=sent or MemoryLog(),
        cards=cards or MemoryCards(),
        **kw,
    )


# --- the card ------------------------------------------------------------------------------


def test_the_card_puts_the_caption_in_a_copy_box_with_buttons() -> None:
    card = card_for(snap(), rules(), media="video")
    text = "\n\n".join(card.parts)
    assert "📸 <b>INSTAGRAM</b> · reel" in text
    assert "<pre>Kacchi &lt;b&gt;Friday&lt;/b&gt; #DhakaKacchi</pre>" in text  # escaped, copyable
    assert "Save the video above" in text and "Tap ✅ below" in text
    buttons = [b for row in card.buttons for b in row]
    assert buttons[0] == {
        "text": "📋 Copy caption",
        "copy_text": {"text": "Kacchi <b>Friday</b> #DhakaKacchi"},
    }
    assert buttons[1]["url"] == "https://www.instagram.com/"
    assert buttons[2] == {"text": "✅ I posted it", "callback_data": f"posted:{VID}"}
    assert len(buttons[2]["callback_data"]) <= 64  # Telegram's limit


def test_a_long_caption_has_no_copy_button_and_threads_prefills_the_post() -> None:
    long = "a" * (COPY_BUTTON + 1)
    card = card_for(snap(caption=long), rules(), media="none")
    assert not any("copy_text" in b for row in card.buttons for b in row)
    threads = card_for(snap("threads", caption="Hot & fresh"), rules(), media="none")
    url = threads.buttons[0][1]["url"]
    assert url == "https://www.threads.com/intent/post?text=Hot%20%26%20fresh"


def test_titles_get_their_own_copy_box_and_options_become_settings() -> None:
    content = {"title": "Kacchi day", "visibility_after_publish": "public", "delivery": "telegram"}
    text = "\n".join(card_for(snap("youtube", **content), rules(), media="video").parts)
    assert "<b>Title</b>" in text and "<pre>Kacchi day</pre>" in text
    assert "• Visibility after publish: public" in text
    assert "delivery" not in text.lower()


def test_a_platform_s_own_settings_are_shown_for_assisted_platforms() -> None:
    text = "\n".join(
        card_for(snap("tiktok", privacy_level="public"), TikTokRules(), media="video").parts
    )
    assert "Who can view: Everyone" in text


def test_a_big_video_is_offered_as_a_link_and_a_missing_one_points_to_drive() -> None:
    link = "\n".join(card_for(snap(), rules(), media="link", link="https://m.test/x").parts)
    assert "https://m.test/x" in link
    missing = "\n".join(card_for(snap(), rules(), media="missing", name="big.mp4").parts)
    assert "Drive media folder" in missing


def test_a_long_card_is_split_over_messages() -> None:
    parts = ["a" * 3000, "b" * 3000, "c" * 10]
    assert [len(m) for m in pack(parts)] == [3000, 3012]
    huge = card_for(snap(caption="x" * 9000), rules(), media="none")
    assert "(cut here" in "\n".join(huge.parts)
    assert all(len(m) <= 3900 for m in pack(huge.parts))


def test_the_posted_card_says_who_and_offers_an_undo() -> None:
    card = HandoverCard("dk", VID, "instagram", "-1001", 7, 3, "CARD", T0)
    html, rows = posted_html(card)
    assert html == "CARD" and rows[0][0]["callback_data"] == f"posted:{VID}"
    done = HandoverCard("dk", VID, "instagram", "-1001", 7, 3, "CARD", T0, T0, "Rahim <x>")
    html, rows = posted_html(done)
    assert html.startswith("✅ <b>Posted by Rahim &lt;x&gt;</b> · 13:00 14 Nov")
    assert rows[0][0]["callback_data"] == f"undo:{VID}"


def test_topics_and_the_sample_card() -> None:
    specs = topic_specs(["instagram", "tiktok", "mastodon"])
    assert [s.name for s in specs] == ["📸 Instagram", "🎵 TikTok", "📣 Mastodon"]
    assert "Sample card" in sample_card("facebook").parts[0]


# --- handing over --------------------------------------------------------------------------


def test_a_video_post_is_sent_to_its_topic_then_the_card_replies_to_it(tmp_path: Path) -> None:
    group, cards, sent = FakeGroup({"instagram": 3}), MemoryCards(), MemoryLog()
    publisher = handover(group, cards, sent)
    handle = publisher.prepare(snap(media=[{"name": "reel.mp4"}]), [rendition(tmp_path)])
    assert handle["kind"] == KIND and group.messages == []  # nothing sent while preparing
    live = publisher.publish(handle)
    video, card = group.messages
    assert video["kind"] == "video" and video["thread"] == 3 and video["file"] == "reel.mp4"
    assert card["reply_to"] == video["id"] and card["thread"] == 3 and card["buttons"]
    assert live.external_id == f"assisted:{VID}"
    assert cards.cards[VID].message_id == card["id"] and cards.cards[VID].thread_id == 3
    assert publisher.find_live(snap(), None) == live


def test_images_go_as_an_album_and_text_posts_have_no_media(tmp_path: Path) -> None:
    group = FakeGroup()
    publisher = handover(group)
    files = [rendition(tmp_path, "a.jpg"), rendition(tmp_path, "b.jpg")]
    publisher.publish(publisher.prepare(snap(media=[{"name": "a.jpg"}, {"name": "b.jpg"}]), files))
    assert group.messages[0]["kind"] == "photos" and group.messages[0]["thread"] is None
    group.messages.clear()
    publisher.publish(publisher.prepare(snap("threads", format="text"), []))
    assert [m["kind"] for m in group.messages] == ["text"]


def test_missing_files_are_rejected_before_anything_is_sent(tmp_path: Path) -> None:
    publisher = handover(FakeGroup())
    with pytest.raises(Rejected):
        publisher.prepare(snap(media=[{"name": "reel.mp4"}]), [])
    gone = Rendition(profile="original", path=str(tmp_path / "gone.mp4"), sha256="c")
    with pytest.raises(Rejected):
        publisher.prepare(snap(media=[{"name": "gone.mp4"}]), [gone])


def test_a_telegram_outage_is_retryable_and_records_nothing(tmp_path: Path) -> None:
    group, sent = FakeGroup(), MemoryLog()
    publisher = handover(group, sent=sent)
    handle = publisher.prepare(snap(), [])
    group.down = True
    with pytest.raises(Retryable):
        publisher.publish(handle)
    assert publisher.find_live(snap(), handle) is None


def test_a_foreign_handle_is_refused() -> None:
    with pytest.raises(Rejected):
        handover(FakeGroup()).publish({"kind": "other"})


# --- routing -------------------------------------------------------------------------------


def test_a_routed_platform_follows_each_post_s_delivery(tmp_path: Path) -> None:
    direct, group = Direct(), FakeGroup()
    publisher = routed(direct, handover(group))
    assert isinstance(publisher, RoutedPublisher) and isinstance(publisher, HandOver)
    assert not publisher.handover_only()
    assert not isinstance(publisher, NativeScheduler)

    normal = snap()
    publisher.publish(publisher.prepare(normal, []))
    assert direct.calls == ["prepare", "publish"] and group.messages == []

    to_group = snap(delivery="telegram")
    publisher.validate(to_group)
    assert "delivery" not in direct.validated[-1].content  # judged as the platform would
    publisher.publish(publisher.prepare(to_group, []))
    assert direct.calls == ["prepare", "publish"] and len(group.messages) == 1
    assert publisher.find_live(to_group, None) is not None
    assert publisher.find_live(normal, None) is None and direct.calls[-1] == "find_live"


def test_a_platform_that_holds_posts_keeps_native_scheduling() -> None:
    direct = NativeDirect()
    publisher = routed(direct, handover(FakeGroup()))
    assert isinstance(publisher, RoutedNativePublisher) and isinstance(publisher, NativeScheduler)
    assert publisher.capabilities == NATIVE_CAPS
    publisher.schedule(snap(), [], T0)
    publisher.cancel({"scheduled": "S1"})
    assert direct.calls == ["schedule", "cancel"]
    with pytest.raises(TypeError):
        RoutedNativePublisher(Direct(), handover(FakeGroup()))


def test_an_assisted_platform_hands_over_only() -> None:
    assert handover(FakeGroup(), only=True).handover_only()


# --- the buttons ---------------------------------------------------------------------------


def sent_card(group: FakeGroup, cards: MemoryCards) -> None:
    publisher = handover(group, cards)
    publisher.publish(publisher.prepare(snap(), []))


def test_tapping_posted_marks_the_card_for_everybody_and_undo_reverts_it() -> None:
    group, cards, clock = FakeGroup(), MemoryCards(), FakeClock()
    sent_card(group, cards)
    group.tap(f"posted:{VID}", who="Rahim")
    report = handle_buttons(GroupDesk(group), cards, clock)
    assert report.handled == 1 and group.pending == []  # forgotten only once handled
    assert cards.cards[VID].posted_by == "Rahim"
    message_id, html, buttons = group.edits[-1]
    assert message_id == cards.cards[VID].message_id and "Posted by Rahim" in html
    assert buttons[0][0]["callback_data"] == f"undo:{VID}"
    assert "Thank you, Rahim" in group.answers[-1][1]

    group.tap(f"undo:{VID}")
    handle_buttons(GroupDesk(group), cards, clock)
    assert cards.cards[VID].posted_by is None and "Posted by" not in group.edits[-1][1]


def test_taps_from_elsewhere_or_on_samples_change_nothing() -> None:
    group, cards = FakeGroup(), MemoryCards()
    group.tap("posted:sample")
    group.tap(f"posted:{VID}", chat="-999")
    group.tap("delete:everything")
    report = handle_buttons(GroupDesk(group), cards, FakeClock())
    assert report.handled == 0 and report.unknown == 1 and group.pending == []
    assert group.edits == []


def test_a_telegram_outage_keeps_the_tap_for_the_next_tick() -> None:
    group, cards = FakeGroup(), MemoryCards()
    sent_card(group, cards)
    group.tap(f"posted:{VID}")
    group.down = True
    assert handle_buttons(GroupDesk(group), cards, FakeClock()).failed
    group.down = False
    assert len(group.pending) == 1
    assert handle_buttons(GroupDesk(group), cards, FakeClock()).handled == 1
