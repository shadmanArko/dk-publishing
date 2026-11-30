"""Reddit, handed to a person for now (see assisted.py).

Reddit rewards people, not brands, and a new account or an obvious ad is removed. So the post is
sent to you on Telegram: the title and text ready to copy, the subreddit and flair named,
and the picture or video attached. You post it from your own account, say who you are,
and tap "I posted it".
"""

from __future__ import annotations

import re

from dk_publishing.adapters.media.public import PublicMedia
from dk_publishing.adapters.platforms.assisted import AssistedPublisher, SentLog
from dk_publishing.application.ports import Notifier
from dk_publishing.domain.capabilities import Capabilities
from dk_publishing.domain.publishing import VariantSnapshot, Violation

MAX_TITLE = 300
MAX_BODY = 10000
MAX_FLAIR = 64
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".gif")
VIDEO_TYPES = (".mp4",)
_SUBREDDIT = re.compile(r"^(?:r/)?([A-Za-z0-9_]{2,21})$")
REMINDERS = (
    "Post as yourself and say you run the kitchen.",
    "No link in the first post, and never the same text in several subreddits.",
)


def subreddit_name(value: object) -> str | None:
    """'berlin' and 'r/berlin' both mean r/berlin (the Sheet list has no prefix), else None."""
    m = _SUBREDDIT.match(str(value or "").strip())
    return f"r/{m.group(1)}" if m else None


class RedditRules:
    label = "Reddit"
    media_optional = True  # a text post is the normal Reddit post

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]:
        c = snapshot.content
        problems: list[Violation] = []
        title = str(c.get("title") or "").strip()
        body = str(c.get("body") or "")
        flair = str(c.get("flair") or "")
        fmt = str(c.get("format") or "")
        names = [str(m.get("name", "")) for m in c.get("media") or []]
        if not title:
            problems.append(Violation("title", "A Reddit post needs a title."))
        elif len(title) > MAX_TITLE:
            problems.append(
                Violation(
                    "title", f"The title is {len(title)} characters; Reddit allows {MAX_TITLE}."
                )
            )
        if not str(c.get("subreddit") or "").strip():
            problems.append(Violation("subreddit", "Name the subreddit, for example r/berlin."))
        elif subreddit_name(c.get("subreddit")) is None:
            problems.append(
                Violation(
                    "subreddit", "The subreddit must look like r/berlin (letters, digits, _)."
                )
            )
        if len(body) > MAX_BODY:
            problems.append(
                Violation("body", f"The text is {len(body)} characters; the limit is {MAX_BODY}.")
            )
        if len(flair) > MAX_FLAIR:
            problems.append(Violation("flair", f"The flair is over {MAX_FLAIR} characters."))
        if body.strip() and (fmt in ("image", "video") or names):
            problems.append(
                Violation("body", "A Reddit picture or video post carries a title only, no text.")
            )
        problems += _media_problems(names, fmt)
        return problems

    def settings(self, snapshot: VariantSnapshot) -> list[str]:
        c = snapshot.content
        lines = [f"Subreddit: {subreddit_name(c.get('subreddit')) or c.get('subreddit') or '?'}"]
        flair = str(c.get("flair") or "").strip()
        if flair:
            lines.append(f"Flair: {flair}")
        title = str(c.get("title") or "").strip()
        if title:
            lines.append(f"Title: {title}")
        return [*lines, *REMINDERS]


def _media_problems(names: list[str], fmt: str) -> list[Violation]:
    """A row without a format (the Sheet) is judged by its files; a named format must match them."""
    video = any(n.lower().endswith(VIDEO_TYPES) for n in names)
    if fmt == "text" and names:
        return [Violation("media", "A text post has no media; use the image or video format.")]
    if fmt in ("image", "video") and not names:
        return [Violation("media", f"A Reddit {fmt} post needs its media.")]
    if (fmt == "video" and not video) or (fmt == "image" and video):
        return [Violation("media", f"The file is not a {fmt}; check the format.")]
    if not names:
        return []
    if len(names) != 1:
        return [Violation("media", "A Reddit post has exactly one picture or one video.")]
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


def build_reddit(
    capabilities: Capabilities,
    notifier: Notifier,
    sent: SentLog,
    public: PublicMedia | None = None,
) -> AssistedPublisher:
    return AssistedPublisher(
        rules=RedditRules(),
        capabilities=capabilities,
        notifier=notifier,
        sent=sent,
        public=public,
    )
