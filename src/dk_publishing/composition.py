"""Composition root: the only module allowed to construct adapters."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from dk_publishing.adapters.auth.admin_login import AdminBackendLogin, login_url_ok
from dk_publishing.adapters.clock import SystemClock
from dk_publishing.adapters.config.platforms import (
    ConfigError,
    Mode,
    PlatformSettings,
    load_platforms,
)
from dk_publishing.adapters.config.review import admin_login_settings, review_settings
from dk_publishing.adapters.config.secrets_file import SecretsFile, split_ref
from dk_publishing.adapters.config.sheet_layout import load_sheet_layout
from dk_publishing.adapters.media.drive_catalog import DriveCatalog, sheet_modified_time
from dk_publishing.adapters.media.drive_store import DriveMediaStore, GoogleDriveDownloader
from dk_publishing.adapters.media.janitor import MediaDiskJanitor
from dk_publishing.adapters.media.preview import PublicLinkPreview
from dk_publishing.adapters.media.public import PublicMediaStore
from dk_publishing.adapters.media.uploads import ALLOWED as UPLOAD_TYPES
from dk_publishing.adapters.media.uploads import (
    DEFAULT_MAX_BYTES,
    CompositeMediaStore,
    UploadStore,
)
from dk_publishing.adapters.notify.telegram import (
    DEFAULT_PATH as DEFAULT_TELEGRAM_PATH,
)
from dk_publishing.adapters.notify.telegram import (
    SetupResult,
    TelegramCredentials,
    TelegramGroup,
    ping_heartbeat,
    run_setup,
    setup_group,
)
from dk_publishing.adapters.notify.webhooks import HttpWebhookSender
from dk_publishing.adapters.persistence.handover_cards import PostgresHandoverCards
from dk_publishing.adapters.persistence.migrate import apply_migrations
from dk_publishing.adapters.persistence.rehearsal import create_rehearsal_drafts
from dk_publishing.adapters.persistence.sent_log import PostgresSentLog
from dk_publishing.adapters.persistence.sync import new_external_id
from dk_publishing.adapters.persistence.unit_of_work import PostgresUnitOfWork
from dk_publishing.adapters.platforms.assisted_build import (
    assisted_rules,
    build_assisted_publisher,
)
from dk_publishing.adapters.platforms.connect import ConnectResult, connect_from_env
from dk_publishing.adapters.platforms.dk_file import (
    DEFAULT_PATH as DEFAULT_CONFIG_PATH,
)
from dk_publishing.adapters.platforms.dk_file import (
    config_path,
    configured_accounts,
    create_template,
    resolve_env,
)
from dk_publishing.adapters.platforms.dry_run import DryRunPublisher, PostgresLedger
from dk_publishing.adapters.platforms.facts import FACTS
from dk_publishing.adapters.platforms.guides import GUIDES
from dk_publishing.adapters.platforms.handover import (
    WELCOME,
    GroupDesk,
    GroupHandover,
    OptionRules,
    pack,
    routed,
    sample_card,
    style_for,
    topic_specs,
)
from dk_publishing.adapters.platforms.live import build_live_publisher, public_media
from dk_publishing.adapters.platforms.live_test import LiveTestResult, run_live_test
from dk_publishing.adapters.platforms.meta_check import (
    MetaReport,
    SwapResult,
    check_meta,
    swap_for_page_token,
)
from dk_publishing.adapters.platforms.meta_credentials import (
    MetaCredentials,
    write_template_from_env,
)
from dk_publishing.adapters.platforms.registry import StaticPublisherRegistry
from dk_publishing.adapters.platforms.setup_check import SetupReport, check_setup
from dk_publishing.adapters.platforms.threads_token import (
    RefreshResult,
    expiry_warnings,
    has_renewable_token,
    refresh_expiring_tokens,
)
from dk_publishing.adapters.sheets.gateway import GoogleSheetGateway
from dk_publishing.adapters.sheets.google_access import (
    AccessReport,
    check_access,
    connect,
    expected_missing_tabs,
)
from dk_publishing.adapters.sheets.sheet_init import POSTS, InitReport, initialise
from dk_publishing.application.ports import (
    AccountInfo,
    ApiKeyInfo,
    DuplicateAccount,
    Notifier,
    NotifyError,
    Publisher,
    UnitOfWork,
    WebhookEndpoint,
)
from dk_publishing.application.services import (
    ApiServices,
    ReviewServices,
    Services,
    SyncServices,
)
from dk_publishing.application.use_cases.api_posts import PostView
from dk_publishing.application.use_cases.approve import approve
from dk_publishing.application.use_cases.group_buttons import ButtonsReport, handle_buttons
from dk_publishing.application.use_cases.media_retention import (
    GRACE,
    STOP_PERCENT,
    PurgeResult,
)
from dk_publishing.application.use_cases.media_retention import purge_media as purge_media_files
from dk_publishing.application.use_cases.results import RunResult
from dk_publishing.application.use_cases.webhooks import (
    DeliveryReport,
    deliver_due,
)
from dk_publishing.application.use_cases.webhooks import has_work as webhooks_have_work_in
from dk_publishing.domain import review as review_links
from dk_publishing.domain.model import Actor, ActorKind
from dk_publishing.domain.timezones import local_to_serial

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
DEFAULT_PLATFORMS_CONFIG = Path(__file__).resolve().parents[2] / "config" / "platforms.yaml"
DEFAULT_SHEET_CONFIG = Path(__file__).resolve().parents[2] / "config" / "sheet.yaml"
DEFAULT_MEDIA_DIR = Path(__file__).resolve().parents[2] / ".media"


def migrate_database(database_url: str, directory: Path = DEFAULT_MIGRATIONS_DIR) -> list[str]:
    return apply_migrations(database_url, directory)


def unit_of_work(database_url: str) -> UnitOfWork:
    return PostgresUnitOfWork(database_url)


def build_services(
    database_url: str,
    platforms_config: Path = DEFAULT_PLATFORMS_CONFIG,
    env: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Services:
    """Wire the platforms named in config. `env` carries what live adapters need (Page id, token
    file, Google key, media folder); without it only dry-run and off platforms can be built.
    With a Telegram group set up (ADR 0027), every platform can also hand a post to the group."""
    env = env or {}
    ledger = PostgresLedger(database_url)
    publishers: dict[str, Publisher] = {}
    group = build_group(env, transport)
    live = group is not None  # a hand-over needs the files downloaded

    def handover(group: TelegramGroup, settings: PlatformSettings, rules: Any, only: bool) -> Any:
        return GroupHandover(
            rules=rules,
            capabilities=settings.capabilities,
            group=group,
            sent=PostgresSentLog(database_url),
            cards=PostgresHandoverCards(database_url),
            public=public_media(env),
            only=only,
        )

    for name, settings in load_platforms(platforms_config).items():
        direct: Publisher
        if settings.mode is Mode.OFF:
            continue
        if settings.mode is Mode.LIVE:
            direct = build_live_publisher(
                name, settings, env, transport, PostgresSentLog(database_url)
            )
            live = True
        elif settings.mode is Mode.ASSISTED:
            if group is not None:  # the group takes the hand-overs instead of your own chat
                publishers[name] = handover(group, settings, assisted_rules(name), only=True)
                continue
            notifier = build_notifier(env, transport)
            if notifier is None:
                raise ConfigError(
                    f"{name} is assisted: it hands posts to you on Telegram, but Telegram is "
                    "not set up (docs/setup/telegram.md)"
                )
            publishers[name] = build_assisted_publisher(
                name, settings, notifier, PostgresSentLog(database_url), public_media(env)
            )
            live = True  # the video is downloaded from Drive before it is handed over
            continue
        elif settings.mode is Mode.DRY_RUN:
            direct = DryRunPublisher(name, settings.capabilities, ledger, clock=SystemClock())
        else:
            raise ConfigError(
                f"platform {name!r} is {settings.mode.value!r} but no such adapter is built yet; "
                "set it to dry_run, assisted, live or off"
            )
        if group is None:
            publishers[name] = direct
        else:
            rules = OptionRules(style_for(name).label, direct.validate)
            publishers[name] = routed(direct, handover(group, settings, rules, only=False))
    return Services(
        uow=lambda: PostgresUnitOfWork(database_url),
        publishers=StaticPublisherRegistry(publishers),
        clock=SystemClock(),
        media_store=_media_store(env) if live else None,
    )


def build_group(
    env: Mapping[str, str], transport: httpx.BaseTransport | None = None
) -> TelegramGroup | None:
    """The Telegram hand-over group, or None when `telegram.group_chat_id` is empty."""
    if not env.get("TELEGRAM_CREDENTIALS_FILE", "").strip():
        return None
    return TelegramCredentials(telegram_path(env)).group(transport)


def telegram_group_setup(
    env: Mapping[str, str],
    platforms_config: Path = DEFAULT_PLATFORMS_CONFIG,
    transport: httpx.BaseTransport | None = None,
) -> SetupResult:
    """`dk telegram group`: find the group, make a topic per platform that is on, pin the how-to."""
    names = [n for n, p in load_platforms(platforms_config).items() if p.mode is not Mode.OFF]
    return setup_group(telegram_path(env), topic_specs(names), WELCOME, transport=transport)


def telegram_group_test(
    env: Mapping[str, str],
    platforms_config: Path = DEFAULT_PLATFORMS_CONFIG,
    transport: httpx.BaseTransport | None = None,
) -> SetupResult:
    """`dk telegram group-test`: a sample card in each platform's topic."""
    try:
        group = build_group(env, transport)
        if group is None:
            return SetupResult(False, ["[FAIL] no group yet; run `make telegram-group` first"])
        lines = []
        for name, settings in load_platforms(platforms_config).items():
            if settings.mode is Mode.OFF:
                continue
            card = sample_card(name)
            messages = pack(card.parts)
            thread = group.topics.get(name)
            reply = None
            for text in messages[:-1]:
                reply = group.send_text(text, thread=thread, reply_to=reply)
            group.send_text(messages[-1], thread=thread, reply_to=reply, buttons=card.buttons)
            lines.append(f"[ok]   sample card sent to {style_for(name).label}")
        return SetupResult(True, lines)
    except (NotifyError, ConfigError) as exc:
        return SetupResult(False, [f"[FAIL] {exc}"])


def handle_group_buttons(database_url: str, env: Mapping[str, str]) -> ButtonsReport | None:
    """Handle taps on "I posted it" in the group; None when no group is set up."""
    group = build_group(env)
    if group is None:
        return None
    return handle_buttons(GroupDesk(group), PostgresHandoverCards(database_url), SystemClock())


def media_folder(env: Mapping[str, str]) -> Path:
    return Path(env.get("MEDIA_DIR", "").strip() or DEFAULT_MEDIA_DIR).expanduser()


def _media_store(env: Mapping[str, str]) -> CompositeMediaStore:
    """Where live platforms get their files: downloaded from Drive into MEDIA_DIR."""
    key = env.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if not key:
        raise ConfigError("a live platform needs GOOGLE_APPLICATION_CREDENTIALS to fetch media")
    _, drive, _, _ = connect(Path(key).expanduser())
    folder = media_folder(env)
    return CompositeMediaStore(
        DriveMediaStore(GoogleDriveDownloader(drive), folder), UploadStore(folder)
    )


def _rehearsal_services(database_url: str) -> Services:
    """Services holding dry-run publishers only, even if the config has live platforms."""
    ledger = PostgresLedger(database_url)
    publishers: dict[str, Publisher] = {
        name: DryRunPublisher(name, settings.capabilities, ledger, clock=SystemClock())
        for name, settings in load_platforms(DEFAULT_PLATFORMS_CONFIG).items()
        if settings.mode is Mode.DRY_RUN
    }
    return Services(
        uow=lambda: PostgresUnitOfWork(database_url),
        publishers=StaticPublisherRegistry(publishers),
        clock=SystemClock(),
    )


def seed_rehearsal(
    database_url: str,
    *,
    count: int,
    spacing: timedelta,
    platforms: Sequence[str] | None = None,
    tenant_id: str = "dk",
) -> list[RunResult]:
    """Create `count` posts spaced `spacing` apart, starting one spacing from now; approve them.

    A rehearsal never touches a live platform: only platforms in `dry_run` mode can be used,
    whatever the config says elsewhere, so it can never make a real post.
    """
    services = _rehearsal_services(database_url)
    dry = [
        name
        for name, settings in load_platforms(DEFAULT_PLATFORMS_CONFIG).items()
        if settings.mode is Mode.DRY_RUN
    ]
    if platforms is None:
        platforms = dry
    refused = [name for name in platforms if name not in dry]
    if refused:
        raise ConfigError(
            f"{', '.join(refused)}: not a dry-run platform, so a rehearsal cannot use it "
            "(live platforms post for real)"
        )
    start = services.clock.now()
    slots = [start + spacing * n for n in range(1, count + 1)]
    drafts = create_rehearsal_drafts(
        database_url,
        tenant_id=tenant_id,
        platforms=platforms,
        slots=slots,
        key_prefix=f"REHEARSAL-{start:%Y%m%d-%H%M%S}",
    )
    actor = Actor(ActorKind.HUMAN, "rehearsal")
    results = []
    for draft in drafts:
        content = {"caption": f"Rehearsal post for {draft.platform}, slot {draft.publish_at:%H:%M}"}
        result, _ = approve(services, draft.id, content, actor)
        results.append(result)
    return results


def check_google(
    credentials_path: Path, sheet_id: str, folder_id: str
) -> tuple[AccessReport, list[str]]:
    """Probe the Sheet and Drive folder. Returns the report and any expected-but-absent tabs."""
    sheets, drive, email, warning = connect(credentials_path)
    report = check_access(sheets, drive, sheet_id=sheet_id, folder_id=folder_id, email=email)
    report.key_file_warning = warning
    tabs = [p.tab for p in load_platforms(DEFAULT_PLATFORMS_CONFIG).values()]
    return report, expected_missing_tabs(report, tabs)


def init_sheet(credentials_path: Path, sheet_id: str, *, dry_run: bool) -> InitReport:
    """Create or repair the Google Sheet layout. Never overwrites existing data."""
    platforms = load_platforms(DEFAULT_PLATFORMS_CONFIG)
    layout = load_sheet_layout(DEFAULT_SHEET_CONFIG, set(platforms))
    sheets, _, _, _ = connect(credentials_path)
    return initialise(sheets, sheet_id, layout, platforms, dry_run=dry_run)


def build_sync_services(
    database_url: str,
    credentials_path: Path,
    sheet_id: str,
    folder_id: str,
    tenant_id: str = "dk",
    env: Mapping[str, str] | None = None,
) -> SyncServices:
    """Everything the Sheet sync needs: the publishing services plus Google Sheet and Drive."""
    platforms = load_platforms(DEFAULT_PLATFORMS_CONFIG)
    layout = load_sheet_layout(DEFAULT_SHEET_CONFIG, set(platforms))
    sheets, drive, _, _ = connect(credentials_path)
    review = review_settings(env or {})
    return SyncServices(
        core=build_services(database_url, env=env),
        sheet=GoogleSheetGateway(sheets, sheet_id=sheet_id, layout=layout, platforms=platforms),
        media=DriveCatalog(drive, folder_id),
        platforms=list(platforms),
        tenant_id=tenant_id,
        review_base_url=review[1] if review else "",
    )


def last_variant_change(database_url: str) -> str:
    """When any post last changed state ("" if none yet). A change here means the Sheet's status
    columns are out of date and a sync should run."""
    with PostgresUnitOfWork(database_url) as uow:
        return uow.variants.last_change()


def sheet_modified_at(credentials_path: Path, sheet_id: str) -> str:
    _, drive, _, _ = connect(credentials_path)
    return sheet_modified_time(drive, sheet_id)


def add_account(
    database_url: str,
    platform: str,
    display_name: str,
    tenant_id: str = "dk",
    external_id: str | None = None,
) -> str:
    """Register an account. `external_id` is the platform's own account id (a Page id, a channel
    id); without one it is a placeholder for a dry-run account. The connect flow will create
    real ones."""
    if platform not in load_platforms(DEFAULT_PLATFORMS_CONFIG):
        raise ConfigError(f"unknown platform {platform!r}; see config/platforms.yaml")
    with PostgresUnitOfWork(database_url) as uow:
        account_id = uow.sync.add_account(
            tenant_id, platform, display_name.strip(), external_id or new_external_id(platform)
        )
        uow.commit()
    return account_id


def list_accounts(database_url: str, tenant_id: str = "dk") -> list[AccountInfo]:
    with PostgresUnitOfWork(database_url) as uow:
        return uow.sync.accounts(tenant_id)


def install_sample(
    database_url: str, credentials_path: Path, sheet_id: str, folder_id: str, tenant_id: str = "dk"
) -> list[str]:
    """Add the sample post and a dry-run account per platform; returns what was done."""
    platforms = load_platforms(DEFAULT_PLATFORMS_CONFIG)
    layout = load_sheet_layout(DEFAULT_SHEET_CONFIG, set(platforms))
    sample = layout.sample
    if not sample:
        raise ConfigError("config/sheet.yaml has no sample section")
    done: list[str] = []
    for key, row in (sample.get("rows") or {}).items():
        try:
            add_account(database_url, key, str(row["account"]), tenant_id)
            done.append(f"added the dry-run account {row['account']!r} for {key}")
        except DuplicateAccount:
            pass

    sheets, _, _, _ = connect(credentials_path)
    gateway = GoogleSheetGateway(sheets, sheet_id=sheet_id, layout=layout, platforms=platforms)
    snapshot = gateway.read()
    post = dict(sample["post"])
    if any(p.post_key == post["post_key"] for p in snapshot.posts):
        done.append(f"{post['post_key']} is already on the Posts tab; left it alone")
        return done
    if snapshot.problems:
        raise ConfigError("; ".join(snapshot.problems))

    gateway.append_row(POSTS, _sample_cells(post))
    done.append(f"added {post['post_key']} to the Posts tab")
    for key, row in (sample.get("rows") or {}).items():
        values = {"post_key": post["post_key"], **row}
        gateway.append_row(platforms[key].tab, _sample_cells(values))
        done.append(f"added a row to {platforms[key].tab}")
    return done


def _sample_cells(cells: Mapping[str, Any]) -> dict[str, Any]:
    """Sample values as they must be stored: dates as Sheet serials, everything else as typed."""
    out: dict[str, Any] = {}
    for name, value in cells.items():
        if name.endswith("slot") and isinstance(value, str):
            out[name] = local_to_serial(datetime.strptime(value, "%Y-%m-%d %H:%M"))
        else:
            out[name] = value
    return out


def meta_init(path: Path | str, env: Mapping[str, str]) -> bool:
    """Create the one-file Meta credentials template (no secrets in it). False if it exists."""
    if split_ref(path)[1] is not None:
        return False  # a section of dk.json; `dk init` made it
    return write_template_from_env(Path(path), env)


def meta_check(path: Path | str, platforms_config: Path = DEFAULT_PLATFORMS_CONFIG) -> MetaReport:
    """Ask Meta what the credentials file's tokens can do. Never posts."""
    return check_meta(MetaCredentials(path), load_platforms(platforms_config))


def meta_page_token(
    path: Path | str, platforms_config: Path = DEFAULT_PLATFORMS_CONFIG
) -> SwapResult:
    """Swap the user token in the credentials file for the Page's own token."""
    return swap_for_page_token(MetaCredentials(path), load_platforms(platforms_config))


def meta_refresh(
    path: Path | str, platforms_config: Path = DEFAULT_PLATFORMS_CONFIG, force: bool = False
) -> RefreshResult:
    """Renew the tokens that expire (and can be renewed) in the credentials file."""
    return refresh_expiring_tokens(
        MetaCredentials(path), load_platforms(platforms_config), force=force
    )


def connect_login(
    platform: str, env: Mapping[str, str], *, check_only: bool = False, again: bool = False
) -> ConnectResult:
    """One-time login setup for a platform that needs it."""
    return connect_from_env(platform, env, check_only=check_only, again=again)


def telegram_path(env: Mapping[str, str]) -> str:
    return env.get("TELEGRAM_CREDENTIALS_FILE", "").strip() or str(DEFAULT_TELEGRAM_PATH)


def telegram_setup(command: str, env: Mapping[str, str]) -> SetupResult:
    """`init`, `chat`, `check` or `test` for the Telegram bot."""
    return run_setup(command, telegram_path(env))


def build_notifier(
    env: Mapping[str, str], transport: httpx.BaseTransport | None = None
) -> Notifier | None:
    """The Telegram notifier, or None when no credentials file is configured (alerts are then
    skipped, never fatal). A configured but incomplete file is an error worth stopping for."""
    if not env.get("TELEGRAM_CREDENTIALS_FILE", "").strip():
        return None
    return TelegramCredentials(telegram_path(env)).notifier(transport)


def build_alert_services(database_url: str) -> Services:
    """Alerts only read Postgres and the clock; no platform is touched."""
    return Services(
        uow=lambda: PostgresUnitOfWork(database_url),
        publishers=StaticPublisherRegistry({}),
        clock=SystemClock(),
    )


def deliver_webhooks(
    database_url: str, env: Mapping[str, str], tenant_id: str = "dk"
) -> DeliveryReport:
    """Queue and send what clients should hear about. Telegram is optional: without it a message
    that was given up on is still recorded, the owner just is not told."""
    try:
        notifier = build_notifier(env)
    except ConfigError:
        notifier = None
    return deliver_due(build_alert_services(database_url), HttpWebhookSender(), notifier, tenant_id)


def webhooks_have_work(database_url: str) -> bool:
    return webhooks_have_work_in(build_alert_services(database_url))


def list_webhooks(database_url: str, tenant_id: str = "dk") -> list[WebhookEndpoint]:
    with build_alert_services(database_url).uow() as uow:
        return uow.webhooks.endpoints(tenant_id)


def disable_webhook(database_url: str, endpoint_id: str, reason: str) -> bool:
    with build_alert_services(database_url).uow() as uow:
        done = uow.webhooks.disable_endpoint(endpoint_id, reason)
        uow.commit()
    return done


def credential_warnings(env: Mapping[str, str]) -> list[str]:
    """Tokens that need attention soon, in words, for the daily digest."""
    ref = env.get("META_CREDENTIALS_FILE", "").strip()
    if not ref or not split_ref(ref)[0].exists():
        return []
    return expiry_warnings(MetaCredentials(ref))


def ping_alive(env: Mapping[str, str]) -> bool | None:
    """Ping the external dead-man's switch. None when none is configured."""
    url = env.get("HEARTBEAT_URL", "").strip()
    return ping_heartbeat(url) if url else None


def environment() -> dict[str, str]:
    """The process environment plus everything in dk.json (when DK_CONFIG_FILE is set)."""
    return resolve_env(os.environ)


def init_config(env: Mapping[str, str]) -> tuple[Path, bool]:
    """Create the empty dk.json (and its folder). Returns its path and whether it was created."""
    path = config_path(env) or DEFAULT_CONFIG_PATH.expanduser()
    return path, create_template(path)


def check_setup_report(env: Mapping[str, str]) -> SetupReport:
    """Test everything in dk.json without posting anything."""
    return check_setup(env, load_platforms(DEFAULT_PLATFORMS_CONFIG))


def live_test(
    platform: str,
    env: Mapping[str, str],
    *,
    text: str | None = None,
    video: Path | None = None,
    confirmed: bool = False,
) -> LiveTestResult:
    """Publish one small real post on a platform and read it back. Needs `confirmed`."""
    settings = load_platforms(DEFAULT_PLATFORMS_CONFIG).get(platform)
    if settings is None:
        raise ConfigError(f"{platform!r} is not in config/platforms.yaml")
    return run_live_test(platform, env, settings, text=text, video=video, confirmed=confirmed)


def renew_tokens(env: Mapping[str, str]) -> RefreshResult | None:
    """Renew the tokens that expire. None when there is nothing to renew (no Meta credentials,
    or no renewable token filled in), so a business without them is never alerted."""
    ref = env.get("META_CREDENTIALS_FILE", "").strip()
    if not ref or not split_ref(ref)[0].exists():
        return None
    if not has_renewable_token(MetaCredentials(ref)):
        return None
    return meta_refresh(ref)


def purge_public_media(env: Mapping[str, str], older_than: timedelta = timedelta(hours=24)) -> int:
    """Remove public links nobody revoked (a run that died). 0 when none are configured."""
    directory, base = env.get("PUBLIC_MEDIA_DIR", "").strip(), env.get("PUBLIC_MEDIA_BASE_URL", "")
    if not directory or not base.strip():
        return 0
    return PublicMediaStore(Path(directory).expanduser(), base).purge_older_than(older_than)


def sync_accounts(
    database_url: str, env: Mapping[str, str], name: str, tenant_id: str = "dk"
) -> list[str]:
    """Create an account named `name` for every platform dk.json holds an id for. Accounts that
    already exist are left alone. Returns a line per platform saying what happened."""
    lines: list[str] = []
    known = {a.platform for a in list_accounts(database_url, tenant_id) if a.display_name == name}
    for platform, external_id in configured_accounts(env):
        if platform not in load_platforms(DEFAULT_PLATFORMS_CONFIG):
            continue
        if platform in known:
            lines.append(f"{platform}: {name!r} already exists")
            continue
        add_account(database_url, platform, name, tenant_id, external_id=external_id)
        lines.append(f"{platform}: added {name!r} (id {external_id})")
    return lines


def health_failures(env: Mapping[str, str]) -> list[str]:
    """What is broken right now, as plain lines, from the same checks as `make check-setup`.
    Nothing is posted. Empty when all is well, or when there is no dk.json to check."""
    if config_path(env) is None:
        return []
    try:
        report = check_setup_report(env)
    except Exception as exc:  # the watchman must never crash on what it is watching
        return [f"the nightly check itself failed ({type(exc).__name__}); run `make check-setup`"]
    return [line for line in report.lines if line.startswith("[FAIL]")]


def build_api_services(
    database_url: str,
    env: Mapping[str, str],
    platforms_config: Path = DEFAULT_PLATFORMS_CONFIG,
    transport: httpx.BaseTransport | None = None,
    tenant_id: str = "dk",
) -> ApiServices:
    """The HTTP API's services: the same publishing services, plus the platform guides (only for
    platforms that are switched on) and the place uploaded files are kept."""
    settings = load_platforms(platforms_config)
    modes = {
        name: s.mode.value
        for name, s in settings.items()
        if s.mode is not Mode.OFF and name in GUIDES
    }
    try:
        limit = int(env.get("API_MAX_UPLOAD_MB", "") or 0) * 1024**2 or DEFAULT_MAX_BYTES
    except ValueError:
        raise ConfigError("API_MAX_UPLOAD_MB must be a whole number of megabytes") from None
    return ApiServices(
        core=build_services(database_url, platforms_config, env, transport),
        guides={name: GUIDES[name] for name in modes},
        modes=modes,
        facts={
            name: replace(FACTS[name], api_version=settings[name].api_version)
            for name in modes
            if name in FACTS
        },
        max_upload_bytes=limit,
        upload_types=UPLOAD_TYPES,
        intake=UploadStore(media_folder(env), max_bytes=limit),
        notifier=build_notifier(env, transport),
        tenant_id=tenant_id,
        disk=MediaDiskJanitor(media_folder(env)),
        webhooks=HttpWebhookSender(),
        key_quota_bytes=_whole(env, "API_KEY_QUOTA_MB", DEFAULT_KEY_QUOTA_MB) * 1024**2,
        disk_stop_percent=_whole(env, "MEDIA_DISK_STOP_PERCENT", STOP_PERCENT),
    )


def publishing_spec(
    database_url: str, env: Mapping[str, str], platform: str | None, fmt: str | None
) -> str:
    """The publishing contract as JSON text, as `GET /v1/spec` serves it."""
    import json

    from dk_publishing.application.use_cases.publishing_spec import build_spec, spec_slice

    spec = spec_slice(build_spec(build_api_services(database_url, env)), platform, fmt)
    return json.dumps(spec, indent=2, ensure_ascii=False)


DEFAULT_KEY_QUOTA_MB = 5120


def build_review_services(
    api: ApiServices,
    env: Mapping[str, str],
    transport: httpx.BaseTransport | None = None,
    database_url: str = "",
) -> ReviewServices | None:
    """The review page's services, or None (the page does not exist) without a usable secret and
    public address. Media previews use the tokenised public links when the server has them."""
    found = review_settings(env)
    if found is None:
        return None
    secret, base = found
    public = public_media(env)
    preview = (
        PublicLinkPreview(UploadStore(media_folder(env)), public, api.core.clock.now)
        if public is not None
        else None
    )
    login = admin_login_settings(env)
    return ReviewServices(
        core=api.core,
        secret=secret,
        base_url=base,
        tenant_id=api.tenant_id,
        preview=preview,
        admin_login=AdminBackendLogin(login[0], transport) if login else None,
        allowed_emails=login[1] if login else frozenset(),
        cards=(
            PostgresHandoverCards(database_url)
            if database_url and build_group(env, transport) is not None
            else None
        ),
    )


def review_link_maker(env: Mapping[str, str]) -> Callable[[date], str] | None:
    """Makes a fresh signed sign-in link for a day's review page; None when the page is off."""
    found = review_settings(env)
    if found is None:
        return None
    secret, base = found
    clock = SystemClock()

    def make(day: date) -> str:
        token = review_links.issue(secret, review_links.LINK, clock.now(), review_links.LINK_TTL)
        return review_links.link_url(base, token, day)

    return make


def init_review(
    env: Mapping[str, str],
    base_url: str,
    *,
    rotate: bool = False,
    admin_login_url: str = "",
    allow_emails: Sequence[str] = (),
) -> tuple[Path, bool]:
    """Write a fresh review secret (and the public address) into dk.json, never printing it.
    Returns (the file, whether a new secret was made). An existing secret is kept unless `rotate`:
    replacing it ends every sign-in link and session already handed out."""
    path = config_path(env)
    if path is None:
        raise ConfigError("DK_CONFIG_FILE is not set; run `make init` and follow what it prints")
    base = review_links.clean_base(base_url)
    if not base.startswith("https://") or "/" in base[len("https://") :]:
        raise ConfigError("--base-url must look like https://publish.example.com (no path)")
    file = SecretsFile(path)
    section = dict(file.read().get("review") or {})
    made = rotate or not str(section.get("secret") or "").strip()
    if made:
        section["secret"] = review_links.new_secret()
    section["public_base_url"] = base
    if admin_login_url:
        if not login_url_ok(admin_login_url) or not admin_login_url.startswith("https://"):
            raise ConfigError("--admin-login-url must be an https address ending in /login")
        section["admin_login_url"] = admin_login_url.strip()
    if allow_emails:
        section["allowed_emails"] = ",".join(sorted({e.strip().lower() for e in allow_emails}))
    file.update({"review": section})
    return path, made


def _whole(env: Mapping[str, str], name: str, default: int) -> int:
    text = env.get(name, "").strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number") from None


def purge_media(
    database_url: str, env: Mapping[str, str], *, dry_run: bool = False, tenant_id: str = "dk"
) -> tuple[PurgeResult, str | None]:
    """Delete media nothing needs any more; also returns the disk warning, if there is one."""
    from dk_publishing.application.use_cases.media_retention import disk_warning

    disk = MediaDiskJanitor(media_folder(env))
    result = purge_media_files(
        build_alert_services(database_url),
        disk,
        grace=timedelta(days=_whole(env, "MEDIA_RETENTION_DAYS", GRACE.days)),
        tenant_id=tenant_id,
        dry_run=dry_run,
    )
    return result, disk_warning(disk.usage())


def _api_core(database_url: str) -> Services:
    return build_alert_services(database_url)  # database and clock only; no platform is touched


def create_api_key(database_url: str, name: str, scope: str, tenant_id: str = "dk") -> str:
    from dk_publishing.application.use_cases.api_keys import create_key

    return create_key(_api_core(database_url), tenant_id, name, scope)


def list_api_keys(database_url: str, tenant_id: str = "dk") -> list[ApiKeyInfo]:
    from dk_publishing.application.use_cases.api_keys import list_keys

    return list_keys(_api_core(database_url), tenant_id)


def revoke_api_key(database_url: str, name: str, tenant_id: str = "dk") -> bool:
    from dk_publishing.application.use_cases.api_keys import revoke_key

    return revoke_key(_api_core(database_url), tenant_id, name)


def approve_api_post(database_url: str, env: Mapping[str, str], post_key: str) -> PostView:
    """The owner approves a post a client submitted as a draft."""
    from dk_publishing.application.use_cases.api_posts import approve_post

    return approve_post(build_api_services(database_url, env), post_key, actor_name="owner")
