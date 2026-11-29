"""The owner's daily review: what the page shows for a day, and what its buttons do (ADR 0025).

Reading is a view over the same rows the API and the Calendar use. Deciding is not a new path at
all: every button ends in `review_drafts`, the function the Sheet's tick boxes already use, so a
post is validated, frozen, hashed and withdrawn exactly as it is everywhere else. The page can
approve only what an agent made (`source = 'agent'`) and only what is still waiting.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from dk_publishing.application.ports import (
    HandOver,
    HandoverCard,
    HandoverCards,
    MediaPreview,
    SyncVariant,
)
from dk_publishing.application.services import Services
from dk_publishing.application.use_cases._common import HANDOVER, delivery_of
from dk_publishing.application.use_cases.api_posts import STATE
from dk_publishing.application.use_cases.review_drafts import (
    MIN_LEAD,
    PAGE_ACTOR,
    awaiting,
    review_drafts,
)
from dk_publishing.domain.model import Actor
from dk_publishing.domain.sheet import CalendarDecision
from dk_publishing.domain.status import VariantStatus
from dk_publishing.domain.timezones import utc_to_berlin

S = VariantStatus
VIDEO_TYPES = (".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv")
GENERAL_FIELDS = ("format", "caption", "media")  # everything else a variant carries is an option
MAX_DECISIONS = 100  # one tap never decides more than this
APPROVABLE = (S.DRAFT, S.PENDING_APPROVAL)
DIRECT = "platform"  # the review page's word for "publish it on the platform as usual"
GROUP = HANDOVER  # "hand it to the Telegram group" (ADR 0027)


@dataclass(frozen=True, slots=True)
class MediaShown:
    """One file of an idea, shown once however many platforms use it."""

    name: str
    kind: str  # "video" | "image"
    url: str | None  # None: nothing to play (no link settings, or the file was removed)
    platforms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class VariantCard:
    variant_id: str
    platform: str
    account: str
    format: str
    caption: str
    slot: datetime  # aware UTC; the page shows it in Berlin time
    state: str  # the API's words: awaiting_approval, scheduled, published, ...
    options: tuple[tuple[str, str], ...]
    media_names: tuple[str, ...]
    can_approve: bool
    can_reject: bool
    note: str  # why a waiting post cannot be approved, or what went wrong
    routes: tuple[str, ...] = (DIRECT,)  # where it may go: DIRECT and/or HANDOVER (ADR 0027)
    route: str = DIRECT  # where it goes (or went)
    posted_by: str = ""  # handed over and someone in the group tapped "I posted it"
    posted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class IdeaCard:
    post_key: str
    created_by: str
    variants: tuple[VariantCard, ...]
    media: tuple[MediaShown, ...]
    other_days: tuple[date, ...]  # the same idea has variants on these other Berlin days

    @property
    def approvable(self) -> tuple[str, ...]:
        return tuple(v.variant_id for v in self.variants if v.can_approve)

    @property
    def rejectable(self) -> tuple[str, ...]:
        return tuple(v.variant_id for v in self.variants if v.can_reject)


@dataclass(frozen=True, slots=True)
class DayReview:
    day: date
    ideas: tuple[IdeaCard, ...]

    @property
    def approvable(self) -> tuple[str, ...]:
        return tuple(i for idea in self.ideas for i in idea.approvable)


@dataclass(frozen=True, slots=True)
class Decided:
    approved: int
    rejected: int
    already: int  # decided meanwhile (elsewhere, or by an earlier tap): nothing was done
    problems: tuple[str, ...]


def berlin_day(moment: datetime) -> date:
    return utc_to_berlin(moment).date()


def _kind(name: str) -> str:
    return "video" if name.lower().endswith(VIDEO_TYPES) else "image"


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list | tuple):
        return ", ".join(_text(v) for v in value)
    return str(value)


def _can_approve(sv: SyncVariant, now: datetime) -> bool:
    return (
        sv.source == "agent"
        and sv.variant.status in APPROVABLE
        and sv.content is not None
        and sv.variant.publish_at >= now + MIN_LEAD
    )


def _note(sv: SyncVariant, now: datetime) -> str:
    status = sv.variant.status
    if awaiting(sv):
        if status is S.INVALID:
            return f"The platform's rules refused it: {sv.last_reason or 'see the Calendar'}."
        if sv.variant.publish_at < now + MIN_LEAD:
            return "Its slot has passed. Reject it; the agent must resubmit."
        if sv.content is None:
            return "Its content is missing. Reject it."
    if status in (S.FAILED, S.EXPIRED, S.UNKNOWN, S.CANCELLED) and sv.last_reason:
        return sv.last_reason
    return ""


def routes_for(services: Services, platform: str) -> tuple[str, ...]:
    """Where a post on this platform can go: published as usual, handed to the Telegram group,
    or both (the owner picks)."""
    try:
        publisher = services.publishers.for_platform(platform)
    except KeyError:
        return (DIRECT,)
    if not isinstance(publisher, HandOver):
        return (DIRECT,)
    return (HANDOVER,) if publisher.handover_only() else (DIRECT, HANDOVER)


def _card(
    sv: SyncVariant,
    now: datetime,
    routes: tuple[str, ...] = (DIRECT,),
    handed: HandoverCard | None = None,
) -> VariantCard:
    content: Mapping[str, Any] = sv.content or {}
    media = content.get("media") or []
    route = HANDOVER if routes == (HANDOVER,) or delivery_of(content) == HANDOVER else DIRECT
    return VariantCard(
        variant_id=sv.variant.id,
        platform=sv.variant.platform,
        account=sv.account_name or "",
        format=str(content.get("format") or ""),
        caption=str(content.get("caption") or ""),
        slot=sv.variant.publish_at,
        state=STATE[sv.variant.status],
        options=tuple(
            (str(k), _text(v))
            for k, v in content.items()
            if k not in GENERAL_FIELDS and v not in (None, "", [], {})
        ),
        media_names=tuple(str(m.get("name", "")) for m in media if isinstance(m, dict)),
        can_approve=_can_approve(sv, now),
        can_reject=awaiting(sv),
        note=_note(sv, now),
        routes=routes,
        route=route,
        posted_by=(handed.posted_by or "") if handed else "",
        posted_at=handed.posted_at if handed else None,
    )


def _media(members: Sequence[SyncVariant], preview: MediaPreview | None) -> tuple[MediaShown, ...]:
    """Each distinct file of the idea once, with the platforms that use it."""
    found: dict[tuple[str, str], tuple[Mapping[str, Any], list[str]]] = {}
    for sv in members:
        for item in (sv.content or {}).get("media") or []:
            if not isinstance(item, dict):
                continue
            key = (str(item.get("sha256") or item.get("media_id") or ""), str(item.get("name")))
            used = found.setdefault(key, (item, []))[1]
            if sv.variant.platform not in used:
                used.append(sv.variant.platform)
    shown = []
    for item, platforms in found.values():
        name = str(item.get("name") or "file")
        url = preview.url_for(item) if preview is not None else None
        shown.append(MediaShown(name, _kind(name), url, tuple(platforms)))
    return tuple(shown)


def load_day(
    services: Services,
    tenant_id: str,
    day: date,
    preview: MediaPreview | None = None,
    cards: HandoverCards | None = None,
) -> DayReview:
    """Every agent post with a slot on this Berlin day, grouped by idea (post_key)."""
    now = services.clock.now()
    with services.uow() as uow:
        every = uow.sync.variants(tenant_id)
    agent = [v for v in every if v.source == "agent"]
    ideas: dict[str, list[SyncVariant]] = {}
    for sv in agent:
        if berlin_day(sv.variant.publish_at) == day:
            ideas.setdefault(sv.post_key, []).append(sv)
    routes = {sv.variant.platform: routes_for(services, sv.variant.platform) for sv in agent}
    shown = [sv.variant.id for members in ideas.values() for sv in members]
    handed = cards.posted(tenant_id, shown) if cards is not None else {}
    found = []
    for key, members in ideas.items():
        members.sort(key=lambda v: (v.variant.publish_at, v.variant.platform))
        elsewhere = sorted(
            {
                berlin_day(v.variant.publish_at)
                for v in agent
                if v.post_key == key and berlin_day(v.variant.publish_at) != day
            }
        )
        found.append(
            IdeaCard(
                post_key=key,
                created_by=members[0].created_by or "",
                variants=tuple(
                    _card(v, now, routes[v.variant.platform], handed.get(v.variant.id))
                    for v in members
                ),
                media=_media(members, preview),
                other_days=tuple(elsewhere),
            )
        )
    found.sort(key=lambda c: (c.variants[0].slot, c.post_key))
    return DayReview(day, tuple(found))


def waiting_on(services: Services, tenant_id: str, day: date) -> int:
    """How many agent posts on this Berlin day wait for the owner and can still be approved."""
    now = services.clock.now()
    with services.uow() as uow:
        every = uow.sync.variants(tenant_id)
    return sum(1 for v in every if _can_approve(v, now) and berlin_day(v.variant.publish_at) == day)


def decide(
    services: Services,
    tenant_id: str,
    variant_ids: Sequence[str],
    *,
    approve: bool,
    actor: Actor = PAGE_ACTOR,
    routes: Mapping[str, str] | None = None,
    everything_to: str | None = None,
) -> Decided:
    """Approve or reject exactly these variants (what the owner saw), through the same function
    the Sheet's tick boxes use. A variant that is no longer waiting is counted, not touched.

    `routes` (variant id -> DIRECT or HANDOVER) is where each approved post goes; `everything_to`
    sends every chosen post that can go there to that route instead (the "all to the group" button).
    """
    wanted = set(variant_ids[:MAX_DECISIONS])
    with services.uow() as uow:
        every = uow.sync.variants(tenant_id)
    chosen = [v for v in every if v.variant.id in wanted and v.source == "agent"]
    deliveries: dict[str, str] = {}
    for v in chosen:
        allowed = routes_for(services, v.variant.platform)
        asked = everything_to or (routes or {}).get(v.variant.id) or ""
        pick = asked if asked in allowed else (HANDOVER if allowed == (HANDOVER,) else "")
        if pick == HANDOVER and allowed != (HANDOVER,):
            deliveries[v.variant.id] = HANDOVER
        elif pick == DIRECT:
            deliveries[v.variant.id] = DIRECT
    decisions = [
        CalendarDecision(
            0, v.post_key, v.variant.platform, v.account_name or "", approve, not approve
        )
        for v in chosen
    ]
    report = review_drafts(
        services,
        tenant_id,
        decisions,
        every,
        actor=actor,
        where="the review page",
        routes=deliveries,
    )
    done = report.approved + report.rejected
    already = max(0, len(wanted) - done - len(report.problems))
    return Decided(report.approved, report.rejected, already, tuple(report.problems))
