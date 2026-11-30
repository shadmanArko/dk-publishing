"""Pinterest, handed to a person for now (see assisted.py).

Pinterest's API needs an approved app, and this project runs on no paid services. So the pin is sent
to you on Telegram: the title, description, board, tags and link ready to copy, and the picture or
video attached. You create the pin on Pinterest and tap "I posted it".
"""

from __future__ import annotations

import re

from dk_publishing.adapters.media.public import PublicMedia
from dk_publishing.adapters.platforms.assisted import AssistedPublisher, SentLog
from dk_publishing.application.ports import Notifier
from dk_publishing.domain.capabilities import Capabilities
from dk_publishing.domain.publishing import VariantSnapshot, Violation

MAX_TITLE = 100
MAX_CAPTION = (
    500  # the description; Pinterest's own pages say 500 or 800, so the safe number is used
)
MAX_BOARD = 100
MAX_TAGS = 10
IMAGE_TYPES = (".jpg", ".jpeg", ".png")
VIDEO_TYPES = (".mp4", ".m4v", ".mov")
_URL = re.compile(r"^https://[^\s/$.?#][^\s]*$", re.IGNORECASE)


def tag_list(value: object) -> list[str]:
    """Tags arrive as 'a, b, c' (the Sheet) or as a list; empty entries are dropped."""
    if isinstance(value, list | tuple):
        items = [str(v) for v in value]
    else:
        items = str(value or "").split(",")
    return [t.strip() for t in items if t.strip()]


class PinterestRules:
    label = "Pinterest"
    media_optional = False  # a pin always has a picture or a video

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]:
        c = snapshot.content
        problems: list[Violation] = []
        title = str(c.get("title") or "").strip()
        caption = str(c.get("caption") or "")
        board = str(c.get("board") or "").strip()
        link = str(c.get("link") or "").strip()
        tags = tag_list(c.get("tags"))
        names = [str(m.get("name", "")) for m in c.get("media") or []]
        if not title:
            problems.append(Violation("title", "A Pinterest pin needs a title."))
        elif len(title) > MAX_TITLE:
            problems.append(
                Violation(
                    "title", f"The title is {len(title)} characters; Pinterest allows {MAX_TITLE}."
                )
            )
        if len(caption) > MAX_CAPTION:
            problems.append(
                Violation(
                    "caption",
                    f"The description is {len(caption)} characters; "
                    f"the limit here is {MAX_CAPTION}.",
                )
            )
        if not board:
            problems.append(Violation("board", "Name the board the pin goes to."))
        elif len(board) > MAX_BOARD:
            problems.append(Violation("board", f"The board name is over {MAX_BOARD} characters."))
        if link and not _URL.match(link):
            problems.append(Violation("link", "The link must be a full https:// address."))
        if len(tags) > MAX_TAGS:
            problems.append(
                Violation("tags", f"A pin takes at most {MAX_TAGS} tags; there are {len(tags)}.")
            )
        problems += _media_problems(names, str(c.get("format") or ""))
        return problems

    def settings(self, snapshot: VariantSnapshot) -> list[str]:
        c = snapshot.content
        lines = [f"Board: {str(c.get('board') or '').strip()}"]
        link = str(c.get("link") or "").strip()
        lines.append(
            f"Link: {link}" if link else "Link: none (add the ordering page if you have it)"
        )
        tags = tag_list(c.get("tags"))
        if tags:
            lines.append(f"Topic tags: {', '.join(tags)}")
        title = str(c.get("title") or "").strip()
        if title:
            lines.append(f"Title: {title}")
        return lines


def _media_problems(names: list[str], fmt: str) -> list[Violation]:
    """A row without a format (the Sheet) is judged by its files; a named format must match them."""
    video = any(n.lower().endswith(VIDEO_TYPES) for n in names)
    if not names:
        return [Violation("media", "A pin needs its picture or video.")]
    if (fmt == "image" and video) or (fmt == "video" and not video):
        return [Violation("media", f"The file is not a {fmt}; check the format.")]
    if len(names) != 1:
        return [Violation("media", "A Pinterest pin has exactly one picture or one video.")]
    allowed = VIDEO_TYPES if video else IMAGE_TYPES
    if not names[0].lower().endswith(allowed):
        return [
            Violation(
                "media",
                f"'{names[0]}' is not an image ({', '.join(IMAGE_TYPES)}) or a video "
                f"({', '.join(VIDEO_TYPES)}).",
            )
        ]
    return []


def build_pinterest(
    capabilities: Capabilities,
    notifier: Notifier,
    sent: SentLog,
    public: PublicMedia | None = None,
) -> AssistedPublisher:
    return AssistedPublisher(
        rules=PinterestRules(),
        capabilities=capabilities,
        notifier=notifier,
        sent=sent,
        public=public,
    )
