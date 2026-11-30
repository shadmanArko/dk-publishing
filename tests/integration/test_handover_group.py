"""The Telegram hand-over group against a real database (ADR 0027).

The owner picks "Telegram group" for a post on the review page; the post is frozen with
`delivery: telegram`, handed to the group at its slot, and a tap on "I posted it" in the group shows
up on the card and on the review page.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dk_publishing.adapters.persistence.handover_cards import PostgresHandoverCards
from dk_publishing.adapters.platforms.assisted_build import assisted_rules
from dk_publishing.adapters.platforms.handover import GroupDesk, GroupHandover, OptionRules, routed
from dk_publishing.adapters.platforms.registry import StaticPublisherRegistry
from dk_publishing.application.ports import HandoverCard, Publisher
from dk_publishing.application.use_cases.group_buttons import handle_buttons
from dk_publishing.application.use_cases.prepare import prepare_variant
from dk_publishing.application.use_cases.publish import publish_variant
from dk_publishing.application.use_cases.results import RunResult
from dk_publishing.domain.publishing import Rendition
from dk_publishing.domain.status import VariantStatus
from dk_publishing.entrypoints.publish_api.app import create_app
from tests.integration.conftest import TENANT
from tests.integration.test_review_page import BASE, DAY, Review
from tests.support import CAPS, T0
from tests.support.fake_telegram import FakeGroup
from tests.support.fake_tiktok import MemoryLog

ROUTABLE = ("instagram", "facebook", "threads", "youtube")
ASSISTED = ("tiktok", "linkedin", "x", "pinterest", "reddit")


class FilesOnDisk:
    """The media store: every approved file is a small local file."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def ensure_local(self, media: Sequence[Mapping[str, Any]]) -> list[Rendition]:
        found = []
        for item in media:
            path = self.folder / str(item.get("name") or "file.mp4")
            path.write_bytes(b"video")
            found.append(Rendition("original", str(path), "sha"))
        return found


class GroupReview(Review):
    """The review page of a server with the Telegram group set up."""

    def __init__(self, conninfo: str, tmp_path: Path) -> None:
        super().__init__(conninfo, tmp_path)
        self.group = FakeGroup({"instagram": 3})
        self.cards = PostgresHandoverCards(conninfo)
        registry = self.rig.api.core.publishers
        assert isinstance(registry, StaticPublisherRegistry)
        self.direct: dict[str, Publisher] = dict(registry._publishers)
        for name in (*ROUTABLE, *ASSISTED):
            direct = self.direct[name]
            only = name in ASSISTED
            rules = assisted_rules(name) if only else OptionRules(name, direct.validate)
            hand = GroupHandover(
                rules=rules,
                capabilities=CAPS,
                group=self.group,
                sent=MemoryLog(),
                cards=self.cards,
                only=only,
            )
            registry._publishers[name] = hand if only else routed(direct, hand)
        self.services = dataclasses.replace(self.services, cards=self.cards)
        app = create_app(self.rig.api, None, self.services)
        self.web = TestClient(app, base_url=BASE, follow_redirects=False)
        self.core = dataclasses.replace(self.rig.api.core, media_store=FilesOnDisk(tmp_path))

    def pick(self, value: str, **routes: str) -> Any:
        form = {"csrf": self.csrf(), "day": DAY, "pick": value}
        form.update({f"route:{k}": v for k, v in routes.items()})
        return self.web.post("/review/decide", data=form)

    def snapshot(self, variant_id: str) -> Mapping[str, Any]:
        with self.rig.api.core.uow() as uow:
            found = uow.variants.snapshot_of(variant_id)
        assert found is not None
        return found

    def run_to_slot(self, variant_id: str) -> VariantStatus:
        """Prepare and publish, as the scheduler would, with the clock at the slot."""
        with self.core.uow() as uow:
            variant = uow.variants.get(variant_id)
        assert variant is not None
        self.rig.clock.set(variant.publish_at - timedelta(minutes=1))
        assert prepare_variant(self.core, variant_id, variant.version) is RunResult.PREPARED
        self.rig.clock.set(variant.publish_at)
        with self.core.uow() as uow:
            prepared = uow.variants.get(variant_id)
        assert prepared is not None
        publish_variant(self.core, variant_id, prepared.version)
        with self.core.uow() as uow:
            done = uow.variants.get(variant_id)
        assert done is not None
        return done.status


@pytest.fixture
def review(conninfo: str, tmp_path: Path) -> GroupReview:
    found = GroupReview(conninfo, tmp_path)
    found.sign_in()
    return found


def test_each_waiting_post_offers_direct_or_the_group(review: GroupReview) -> None:
    review.idea("a-1")
    ids = review.ids("a-1")
    html = review.page().text
    instagram = ids["instagram"]
    assert f'name="route:{instagram}" value="platform" checked' in html
    assert f'name="route:{instagram}" value="telegram"' in html
    assert f'name="route:{ids["tiktok"]}"' not in html  # handed over anyway: no choice
    assert "📨 Telegram group</span>" in html
    assert "every one to the Telegram group" in html
    assert html.count("<form") == 2  # the day picker and the one form every button belongs to


def test_choosing_the_group_freezes_the_route_and_hands_it_over_at_the_slot(
    review: GroupReview,
) -> None:
    review.idea("a-1")
    ids = review.ids("a-1")
    answer = review.pick(f"approve:{ids['instagram']}", **{ids["instagram"]: "telegram"})
    assert "approved 1" in answer.text, answer.text
    assert review.snapshot(ids["instagram"])["delivery"] == "telegram"
    assert "📨 Telegram group" in answer.text  # the chip that replaces the switch

    assert review.run_to_slot(ids["instagram"]) is VariantStatus.PUBLISHED
    video, card = review.group.messages
    assert video["thread"] == 3 and card["reply_to"] == video["id"]
    assert "<pre>Caption for instagram &lt;b&gt;a-1&lt;/b&gt;</pre>" in card["html"]
    stored = review.cards.get(TENANT, ids["instagram"])
    assert stored is not None and stored.message_id == card["id"]

    review.group.tap(f"posted:{ids['instagram']}", who="Rahim")
    assert handle_buttons(GroupDesk(review.group), review.cards, review.rig.clock).handled == 1
    assert "Posted by Rahim" in review.group.edits[-1][1]
    review.sign_in()  # the clock moved two days on: the morning's session has ended
    assert "✅ Posted by Rahim" in review.page().text


def test_choosing_direct_keeps_the_platform(review: GroupReview) -> None:
    review.idea("a-1", platforms=("instagram",))
    ids = review.ids("a-1")
    assert "approved 1" in review.pick(f"approve:{ids['instagram']}").text
    assert "delivery" not in review.snapshot(ids["instagram"])
    assert review.run_to_slot(ids["instagram"]) is VariantStatus.PUBLISHED
    assert review.group.messages == []


def test_approve_all_to_the_group_routes_every_post_that_can_go(review: GroupReview) -> None:
    review.idea("a-1", platforms=("instagram", "youtube", "tiktok"))
    ids = review.ids("a-1")
    answer = review.pick(f"approve-group:{','.join(ids.values())}")
    assert "approved 3" in answer.text, answer.text
    assert review.snapshot(ids["instagram"])["delivery"] == "telegram"
    assert review.snapshot(ids["youtube"])["delivery"] == "telegram"
    assert "delivery" not in review.snapshot(ids["tiktok"])  # always handed over anyway
    assert review.run_to_slot(ids["tiktok"]) is VariantStatus.PUBLISHED
    assert any("TIKTOK" in m.get("html", "") for m in review.group.messages)


def test_a_post_meant_for_a_removed_group_fails_instead_of_posting(review: GroupReview) -> None:
    review.idea("a-1", platforms=("instagram",))
    vid = review.ids("a-1")["instagram"]
    review.pick(f"approve:{vid}", **{vid: "telegram"})
    plain = dataclasses.replace(
        review.core, publishers=StaticPublisherRegistry(review.direct)
    )  # the server restarted without a group
    with plain.uow() as uow:
        variant = uow.variants.get(vid)
    assert variant is not None
    review.rig.clock.set(variant.publish_at - timedelta(minutes=1))
    assert prepare_variant(plain, vid, variant.version) is RunResult.FAILED
    assert review.state("a-1")["instagram"] == "failed"


def test_the_route_needs_the_owner_an_agent_cannot_ask_for_the_group(review: GroupReview) -> None:
    media = review.rig.upload("x.mp4")
    variant = {
        "platform": "instagram",
        "format": "reel",
        "caption": "c",
        "media": [media],
        "slot": f"{DAY}T13:00:00+01:00",
        "options": {"delivery": "telegram"},
    }
    answer = review.rig.call(
        "POST", "/v1/posts/batch", json={"posts": [{"post_key": "x", "variants": [variant]}]}
    )
    assert answer.json()["ok"] == 0, answer.text


def test_cards_are_stored_and_marked(conninfo: str, review: GroupReview) -> None:
    review.idea("a-1", platforms=("instagram",))
    vid = review.ids("a-1")["instagram"]
    cards = PostgresHandoverCards(conninfo)
    card = HandoverCard(TENANT, vid, "instagram", "-1001", 5, None, "<b>x</b>", T0)
    cards.record(card)
    cards.record(dataclasses.replace(card, message_id=6))  # sent again: the newest one counts
    assert cards.get(TENANT, vid) == dataclasses.replace(card, message_id=6)
    marked = cards.set_posted(TENANT, vid, "Rahim", T0)
    assert marked is not None and marked.posted_by == "Rahim" and marked.posted_at == T0
    assert cards.posted(TENANT, [vid])[vid].posted_by == "Rahim"
    assert cards.posted(TENANT, []) == {}
    assert cards.set_posted(TENANT, "sample", "x", T0) is None
    assert cards.get(TENANT, "sample") is None
    assert re.fullmatch(r"[0-9a-f-]{36}", vid)
