"""X (Twitter), handed to a person for now (see assisted.py).

Posting through the X API needs a paid developer plan, and this project runs on no paid services.
So the post is sent to you on Telegram: the text ready to copy and the images or video attached,
and you post it on X. The card carries X's own compose link.
"""

from __future__ import annotations

from dk_publishing.adapters.media.public import PublicMedia
from dk_publishing.adapters.platforms.assisted import AssistedPublisher, SentLog
from dk_publishing.application.ports import Notifier
from dk_publishing.domain.capabilities import Capabilities
from dk_publishing.domain.publishing import VariantSnapshot, Violation

MAX_CAPTION = 280
MAX_IMAGES = 4
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".gif")
VIDEO_TYPES = (".mp4", ".mov")


class XRules:
    label = "X"
    media_optional = True  # a text-only post is a normal post on X

    def validate(self, snapshot: VariantSnapshot) -> list[Violation]:
        c = snapshot.content
        problems: list[Violation] = []
        caption = str(c.get("caption") or "")
        names = [str(m.get("name", "")) for m in c.get("media") or []]
        if len(caption) > MAX_CAPTION:
            problems.append(
                Violation(
                    "caption",
                    f"The caption is {len(caption)} characters; X allows {MAX_CAPTION}.",
                )
            )
        if not caption.strip() and not names:
            problems.append(Violation("caption", "A text-only X post needs a caption."))
        problems += _media_problems(names, str(c.get("format") or ""))
        return problems

    def settings(self, snapshot: VariantSnapshot) -> list[str]:
        return ["Keep any link out of the post: put it in your profile."]


def _media_problems(names: list[str], fmt: str) -> list[Violation]:
    """A row without a format (the Sheet) is judged by its files; a named format must match them."""
    video = any(n.lower().endswith(VIDEO_TYPES) for n in names)
    if fmt == "text" and names:
        return [Violation("media", "A text post has no media; use the image or video format.")]
    if fmt in ("image", "video") and not names:
        return [Violation("media", f"An X {fmt} post needs its media.")]
    if (fmt == "video" and not video) or (fmt == "image" and video):
        return [Violation("media", f"The files are not a {fmt}; check the format.")]
    if not names:
        return []
    if video:
        if len(names) != 1:
            return [Violation("media", "An X video post has exactly one video file.")]
        return []
    if len(names) > MAX_IMAGES:
        return [Violation("media", f"An X post takes at most {MAX_IMAGES} images.")]
    bad = [n for n in names if not n.lower().endswith(IMAGE_TYPES)]
    if bad:
        return [
            Violation(
                "media",
                f"'{bad[0]}' is not an image ({', '.join(IMAGE_TYPES)}) or a video "
                f"({', '.join(VIDEO_TYPES)}).",
            )
        ]
    return []


def build_x(
    capabilities: Capabilities,
    notifier: Notifier,
    sent: SentLog,
    public: PublicMedia | None = None,
) -> AssistedPublisher:
    return AssistedPublisher(
        rules=XRules(),
        capabilities=capabilities,
        notifier=notifier,
        sent=sent,
        public=public,
    )
