"""Which platform is handed to a person, and with what rules."""

from __future__ import annotations

from dk_publishing.adapters.config.platforms import ConfigError, PlatformSettings
from dk_publishing.adapters.media.public import PublicMedia
from dk_publishing.adapters.platforms.assisted import AssistedRules, SentLog
from dk_publishing.adapters.platforms.linkedin import LinkedInRules, build_linkedin
from dk_publishing.adapters.platforms.pinterest import PinterestRules, build_pinterest
from dk_publishing.adapters.platforms.reddit import RedditRules, build_reddit
from dk_publishing.adapters.platforms.tiktok import TikTokRules, build_tiktok
from dk_publishing.adapters.platforms.x import XRules, build_x
from dk_publishing.application.ports import Notifier, Publisher


def assisted_rules(name: str) -> AssistedRules:
    """What a hand-over card for this platform checks and shows."""
    if name == "tiktok":
        return TikTokRules()
    if name == "linkedin":
        return LinkedInRules()
    if name == "x":
        return XRules()
    if name == "pinterest":
        return PinterestRules()
    if name == "reddit":
        return RedditRules()
    raise ConfigError(f"platform {name!r} is assisted but has no hand-over rules yet")


def build_assisted_publisher(
    name: str,
    settings: PlatformSettings,
    notifier: Notifier,
    sent: SentLog,
    public: PublicMedia | None = None,
) -> Publisher:
    if name == "tiktok":
        return build_tiktok(settings.capabilities, notifier, sent, public)
    if name == "linkedin":
        return build_linkedin(settings.capabilities, notifier, sent, public)
    if name == "x":
        return build_x(settings.capabilities, notifier, sent, public)
    if name == "pinterest":
        return build_pinterest(settings.capabilities, notifier, sent, public)
    if name == "reddit":
        return build_reddit(settings.capabilities, notifier, sent, public)
    raise ConfigError(f"platform {name!r} is assisted but has no hand-over rules yet")
