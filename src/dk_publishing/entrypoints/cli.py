"""Admin commands: migrate, sync, account, sheet init/sample, check-google, seed-rehearsal."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from googleapiclient.errors import HttpError

from dk_publishing import composition
from dk_publishing.adapters.config.platforms import ConfigError
from dk_publishing.adapters.sheets.google_access import CredentialsError
from dk_publishing.application.ports import DuplicateAccount
from dk_publishing.application.use_cases.sync_sheet import sync_sheet


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return _run(argv)
    except ConfigError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 2


def _env() -> dict[str, str]:
    """The environment plus dk.json: the one place every id, key and token comes from."""
    return composition.environment()


def _run(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dk")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply database migrations")
    commands.add_parser("init", help="create dk.json, the one file for every id, key and token")
    commands.add_parser("check-setup", help="test everything in dk.json (posts nothing)")
    commands.add_parser(
        "check-google", help="test the Google service account, Sheet and Drive folder"
    )
    sheet = commands.add_parser("sheet", help="Google Sheet commands")
    sheet_commands = sheet.add_subparsers(dest="sheet_command", required=True)
    init = sheet_commands.add_parser(
        "init", help="create or repair the Sheet layout (never overwrites data)"
    )
    init.add_argument(
        "--dry-run", action="store_true", help="show what would change; write nothing"
    )
    sheet_commands.add_parser("sample", help="add the sample post to the Sheet")
    sync = commands.add_parser("sync", help="read the Sheet and update posts now")
    sync.add_argument(
        "--allow-cancellations", action="store_true", help="skip the bulk-cancel guard"
    )
    meta = commands.add_parser("meta", help="the one-file Meta credentials")
    meta_commands = meta.add_subparsers(dest="meta_command", required=True)
    meta_commands.add_parser("init", help="create the one-file credentials template")
    meta_commands.add_parser("check", help="test the tokens without posting anything")
    meta_commands.add_parser(
        "page-token", help="swap the user token in the file for the Page's own token"
    )
    refresh = meta_commands.add_parser("refresh", help="renew the tokens that expire")
    refresh.add_argument("--force", action="store_true", help="renew even if refreshed recently")
    telegram = commands.add_parser("telegram", help="Telegram alerts: setup and tests")
    telegram.add_argument(
        "telegram_command",
        choices=["init", "chat", "check", "test", "group", "group-test"],
        help="init: create file; chat: find chat id; check: test bot; test: message you; "
        "group: connect the hand-over group; group-test: a sample card in each topic",
    )
    live = commands.add_parser(
        "live-test", help="really publish one small test post and read it back"
    )
    live.add_argument("platform")
    live.add_argument("--text", help="the post text (default: a dated test message)")
    live.add_argument("--video", type=Path, help="a video file (video-only platforms need one)")
    live.add_argument("--yes", action="store_true", help="confirm that this posts for real")
    alerts = commands.add_parser("alerts", help="send pending alerts or the digest now")
    alerts.add_argument("what", choices=["pending", "digest"])
    connect = commands.add_parser("connect", help="one-time login setup for a platform")
    connect.add_argument("platform")
    connect.add_argument("--check", action="store_true", help="only test the saved login")
    connect.add_argument(
        "--again", action="store_true", help="sign in again even if already signed in"
    )
    account = commands.add_parser("account", help="dry-run accounts")
    account_commands = account.add_subparsers(dest="account_command", required=True)
    account_commands.add_parser("list", help="list accounts")
    sync_accounts = account_commands.add_parser(
        "sync", help="create an account for every platform dk.json has an id for"
    )
    sync_accounts.add_argument("--name", required=True, help="display name for the accounts")
    add = account_commands.add_parser("add", help="add a dry-run account")
    add.add_argument("platform")
    add.add_argument("name", help="display name, as it appears in the Sheet dropdown")
    add.add_argument(
        "--external-id", help="the platform's own account id (see the platform's docs)"
    )
    api = commands.add_parser("api", help="the HTTP API: keys, approvals, server")
    api_commands = api.add_subparsers(dest="api_command", required=True)
    key = api_commands.add_parser("key-create", help="make a key for a client (shown once)")
    key.add_argument("name", help="who the key is for, e.g. content-agent")
    key.add_argument(
        "--right",
        choices=["read", "draft", "approve"],
        default="draft",
        help="draft (default): may create posts that wait for you; approve: may publish directly",
    )
    api_commands.add_parser("keys", help="list keys")
    revoke = api_commands.add_parser("key-revoke", help="stop a key working")
    revoke.add_argument("name")
    api_commands.add_parser("webhooks", help="list every webhook clients registered")
    hook_off = api_commands.add_parser("webhook-disable", help="stop sending to one webhook")
    hook_off.add_argument("id", help="the id shown by `dk api webhooks`")
    approve = api_commands.add_parser(
        "approve", help="approve a post a client submitted as a draft"
    )
    approve.add_argument("post_key")
    spec = api_commands.add_parser(
        "spec", help="print the publishing contract (what every platform accepts) as JSON"
    )
    spec.add_argument("--platform", help="only this platform")
    spec.add_argument("--format", dest="fmt", help="only this format (needs --platform)")
    mcp = api_commands.add_parser(
        "mcp-config", help="settings to connect an agent to the MCP endpoint (no key inside)"
    )
    mcp.add_argument("--client", default="claude-code", help="claude-code, claude-desktop, ...")
    mcp.add_argument("--site", default="", help="the API domain; default: API_SITE")
    serve = api_commands.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    review = commands.add_parser("review", help="the owner's daily review page (ADR 0025)")
    review_commands = review.add_subparsers(dest="review_command", required=True)
    review_link = review_commands.add_parser(
        "link", help="print a fresh sign-in link for the review page (valid 24 hours)"
    )
    review_link.add_argument(
        "--day", help="open this day (YYYY-MM-DD); default: today, Berlin time"
    )
    review_init = review_commands.add_parser(
        "init", help="make the review secret in dk.json (never shown) and set the page's address"
    )
    review_init.add_argument(
        "--base-url",
        required=True,
        help="the API's public address, e.g. https://publish.example.com",
    )
    review_init.add_argument(
        "--rotate", action="store_true", help="replace an existing secret (old links stop working)"
    )
    review_init.add_argument(
        "--admin-login-url",
        default="",
        help="sign in with the admin panel login: its address, e.g. https://api.example.com/v1/admin/login",
    )
    review_init.add_argument(
        "--allow-email",
        action="append",
        default=[],
        help="an admin email allowed to sign in that way (repeat for more people)",
    )
    media = commands.add_parser("media", help="the media disk: clean up files nothing needs")
    media_commands = media.add_subparsers(dest="media_command", required=True)
    purge = media_commands.add_parser(
        "purge", help="delete media no post needs any more (what the nightly job does)"
    )
    purge.add_argument("--dry-run", action="store_true", help="only list what would be deleted")
    rehearsal = commands.add_parser(
        "seed-rehearsal", help="create approved dry-run posts a few minutes from now"
    )
    rehearsal.add_argument("--count", type=int, default=4)
    rehearsal.add_argument("--spacing-minutes", type=int, default=2)
    rehearsal.add_argument(
        "--platforms", default="", help="comma-separated; default: every platform switched on"
    )
    args = parser.parse_args(argv)

    if args.command == "live-test":
        return _live_test(args)
    if args.command == "init":
        return _init()
    if args.command == "check-setup":
        return _check_setup()
    if args.command == "check-google":
        return _check_google()
    if args.command == "sheet":
        return _sample() if args.sheet_command == "sample" else _sheet_init(dry_run=args.dry_run)
    if args.command == "sync":
        return _sync(allow_cancellations=args.allow_cancellations)
    if args.command == "account":
        return _account(args)
    if args.command == "connect":
        return _connect(args.platform, check_only=args.check, again=args.again)
    if args.command == "telegram":
        return _telegram(args.telegram_command)
    if args.command == "meta":
        return _meta(args.meta_command, force=getattr(args, "force", False))
    if args.command == "review":
        return _review(args)  # needs no database: it only signs and prints
    if args.command == "api" and args.api_command == "mcp-config":
        return _api(args, "")  # prints settings only: needs no database

    database_url = _env().get("DATABASE_URL", "").strip()
    if not database_url:
        print("DATABASE_URL is required and has no default.", file=sys.stderr)
        return 2

    if args.command == "alerts":
        return _alerts(database_url, args.what)
    if args.command == "api":
        return _api(args, database_url)
    if args.command == "media":
        return _media(database_url, dry_run=args.dry_run)
    if args.command == "migrate":
        applied = composition.migrate_database(database_url)
        print("\n".join(f"applied {name}" for name in applied) or "already up to date")
    elif args.command == "seed-rehearsal":
        results = composition.seed_rehearsal(
            database_url,
            count=args.count,
            spacing=timedelta(minutes=args.spacing_minutes),
            platforms=[p.strip() for p in args.platforms.split(",") if p.strip()] or None,
        )
        print(f"approved {len(results)} variants; the sensor will publish them in dry-run")
    return 0


def _check_google() -> int:
    wanted = ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_SHEET_ID", "GOOGLE_DRIVE_FOLDER_ID")
    values = {name: _env().get(name, "").strip() for name in wanted}
    missing = [name for name, value in values.items() if not value]
    if missing:
        print(f"Set in .env: {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        report, absent_tabs = composition.check_google(
            Path(values["GOOGLE_APPLICATION_CREDENTIALS"]).expanduser(),
            values["GOOGLE_SHEET_ID"],
            values["GOOGLE_DRIVE_FOLDER_ID"],
        )
    except CredentialsError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    print(f"[ok]   key loaded for {report.service_account_email}")
    if report.key_file_warning:
        print(f"[warn] {report.key_file_warning}")
    if report.sheet_title is not None:
        edit = {True: "can edit", False: "VIEW ONLY", None: "edit rights unknown"}[
            report.can_edit_sheet
        ]
        print(f"[ok]   Sheet {report.sheet_title!r}: {len(report.sheet_tabs)} tabs, {edit}")
        if absent_tabs:
            print(f"[todo] tabs not created yet: {', '.join(absent_tabs)} (sheet setup comes next)")
    if report.folder_name is not None:
        more = "+" if report.folder_files_truncated else ""
        print(f"[ok]   Drive folder {report.folder_name!r}: {report.folder_files}{more} items")
    for problem in report.problems:
        print(f"[FAIL] {problem}")
    return 0 if report.ok else 1


def _sheet_init(*, dry_run: bool) -> int:
    path, sheet_id = (
        _env().get("GOOGLE_APPLICATION_CREDENTIALS", ""),
        _env().get("GOOGLE_SHEET_ID", ""),
    )
    if not path.strip() or not sheet_id.strip():
        print("Set GOOGLE_APPLICATION_CREDENTIALS and GOOGLE_SHEET_ID in .env", file=sys.stderr)
        return 2
    try:
        report = composition.init_sheet(Path(path).expanduser(), sheet_id.strip(), dry_run=dry_run)
    except CredentialsError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    except HttpError as exc:
        print(
            f"[FAIL] Google refused the request ({exc.resp.status}). Run: make check-google",
            file=sys.stderr,
        )
        return 1

    verb = "would" if dry_run else "did"
    if report.timezone_set:
        print(f"[{verb}] set the Sheet time zone to {report.timezone_set}")
    for old, new in report.renamed:
        print(f"[{verb}] rename the blank tab {old!r} to {new!r}")
    if report.created:
        print(f"[{verb}] create {len(report.created)} tabs: {', '.join(report.created)}")
    for tab, added in report.headers_added.items():
        if added and tab not in report.created:
            print(f"[{verb}] add headers to {tab!r}: {', '.join(added)}")
    if report.readme_written:
        print(f"[{verb}] write the README text")
    if report.reordered:
        print(f"[{verb}] put the tabs in order")
    if report.formatted:
        print(
            f"[{verb}] (re)apply formatting, dropdowns and protection "
            f"on {len(report.formatted)} tabs"
        )
    if report.left_alone:
        print(f"[keep] left alone (not ours): {', '.join(report.left_alone)}")
    for problem in report.problems:
        print(f"[FAIL] {problem}")
    if dry_run:
        print("Dry run: nothing was written. Run without --dry-run to apply.")
    return 0 if not report.problems else 1


def _google_env() -> dict[str, str] | None:
    wanted = (
        "DATABASE_URL",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_SHEET_ID",
        "GOOGLE_DRIVE_FOLDER_ID",
    )
    values = {name: _env().get(name, "").strip() for name in wanted}
    missing = [name for name, value in values.items() if not value]
    if missing:
        print(f"Set in .env: {', '.join(missing)}", file=sys.stderr)
        return None
    return values


def _sync(*, allow_cancellations: bool) -> int:
    env = _google_env()
    if env is None:
        return 2
    try:
        services = composition.build_sync_services(
            env["DATABASE_URL"],
            Path(env["GOOGLE_APPLICATION_CREDENTIALS"]).expanduser(),
            env["GOOGLE_SHEET_ID"],
            env["GOOGLE_DRIVE_FOLDER_ID"],
            env=_env(),
        )
        report = sync_sheet(services, allow_cancellations=allow_cancellations)
    except CredentialsError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    except HttpError as exc:
        print(
            f"[FAIL] Google refused the request ({exc.resp.status}). Run: make check-google",
            file=sys.stderr,
        )
        return 1

    print(
        f"created {report.created}, approved {report.approved}, invalid {report.marked_invalid}, "
        f"approvals withdrawn {report.withdrawn}, cancelled {report.cancelled}, "
        f"already live {report.left_live}, busy {report.busy}; wrote {report.cells_written} cells"
    )
    for problem in report.problems:
        print(f"[warn] {problem}")
    for error in report.errors:
        print(f"[FAIL] {error}")
    if report.halted:
        print(f"[HALTED] {report.halted}")
    return 1 if (report.halted or report.errors) else 0


def _account(args: argparse.Namespace) -> int:
    database_url = _env().get("DATABASE_URL", "").strip()
    if not database_url:
        print("DATABASE_URL is required and has no default.", file=sys.stderr)
        return 2
    if args.account_command == "list":
        for a in composition.list_accounts(database_url):
            print(f"{a.platform:<10} {a.display_name or '(no name)':<30} {a.status}")
        return 0
    if args.account_command == "sync":
        lines = composition.sync_accounts(database_url, _env(), args.name)
        print("\n".join(lines) or "dk.json holds no account ids yet")
        return 0
    try:
        composition.add_account(
            database_url, args.platform, args.name, external_id=args.external_id
        )
    except (ConfigError, DuplicateAccount) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print(f"added {args.name!r} for {args.platform}; it appears in the Sheet's account dropdown")
    return 0


def _sample() -> int:
    env = _google_env()
    if env is None:
        return 2
    try:
        done = composition.install_sample(
            env["DATABASE_URL"],
            Path(env["GOOGLE_APPLICATION_CREDENTIALS"]).expanduser(),
            env["GOOGLE_SHEET_ID"],
            env["GOOGLE_DRIVE_FOLDER_ID"],
        )
    except (CredentialsError, ConfigError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print("\n".join(f"[did] {line}" for line in done))
    return 0


def _meta(command: str, *, force: bool = False) -> int:
    path = Path(_env().get("META_CREDENTIALS_FILE", "").strip() or meta_default()).expanduser()
    if command == "init":
        created = composition.meta_init(path, _env())
        if not created:
            print(f"{path} already exists; left it alone")
            return 0
        print(f"[did] created {path} (owner-only permissions, outside the repo)")
        print("Open it, paste each token between the quotes, then run: make meta-check")
        if not _env().get("META_CREDENTIALS_FILE", "").strip():
            print(f"Also add this line to .env:  META_CREDENTIALS_FILE={path}")
        return 0
    if command == "refresh":
        try:
            outcome = composition.meta_refresh(path, force=force)
        except ConfigError as exc:
            print(f"[FAIL] {exc}", file=sys.stderr)
            return 1
        print(f"[{'ok' if outcome.ok else 'FAIL'}]   {outcome.message}")
        return 0 if outcome.ok else 1
    if command == "page-token":
        try:
            result = composition.meta_page_token(path)
        except ConfigError as exc:
            print(f"[FAIL] {exc}", file=sys.stderr)
            return 1
        print(f"[{'ok' if result.ok else 'FAIL'}]   {result.message}")
        if result.changed:
            print("Now run: make meta-check")
        return 0 if result.ok else 1
    try:
        report = composition.meta_check(path)
    except ConfigError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print("\n".join(report.lines))
    return 1 if report.problems else 0


def meta_default() -> str:
    from dk_publishing.adapters.platforms.meta_credentials import DEFAULT_PATH

    return str(DEFAULT_PATH)


def _connect(platform: str, *, check_only: bool, again: bool = False) -> int:
    try:
        result = composition.connect_login(platform, _env(), check_only=check_only, again=again)
    except ConfigError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print("\n".join(result.lines))
    return 0 if result.ok else 1


def _telegram(command: str) -> int:
    try:
        if command == "group":
            result = composition.telegram_group_setup(_env())
        elif command == "group-test":
            result = composition.telegram_group_test(_env())
        else:
            result = composition.telegram_setup(command, _env())
    except ConfigError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print("\n".join(result.lines))
    return 0 if result.ok else 1


def _media(database_url: str, *, dry_run: bool) -> int:
    result, warning = composition.purge_media(database_url, _env(), dry_run=dry_run)
    verb = "would delete" if dry_run else "deleted"
    for file in result.removed:
        print(f"{verb} {file.name} ({file.size // 1024} KB)")
    print(f"{verb} {len(result.removed)} file(s), {result.bytes // 1024**2} MB")
    if warning:
        print(warning)
    return 0


def _host(url: str) -> str:
    """Only the host: an address may carry a secret in its path or query."""
    from urllib.parse import urlparse

    return urlparse(url).hostname or "?"


def _api(args: argparse.Namespace, database_url: str) -> int:
    from dk_publishing.application.ports import DuplicateKey
    from dk_publishing.application.use_cases.api_posts import ApiError

    command = args.api_command
    if command == "mcp-config":
        from dk_publishing.entrypoints.publish_mcp.clients import CLIENTS, client_config, endpoint

        if args.client not in CLIENTS:
            print(f"[FAIL] --client must be one of: {', '.join(CLIENTS)}", file=sys.stderr)
            return 1
        url = endpoint(args.site or _env().get("API_SITE", ""))
        print(client_config(args.client, url))
        print(
            "Create the key in your own terminal: dk api key-create NAME --right draft (or read),"
        )
        print("then export DK_PUBLISH_KEY=... in the shell or tool that runs the agent.")
        return 0
    if command == "serve":
        import uvicorn

        uvicorn.run(
            "dk_publishing.entrypoints.publish_api.main:build_app",
            factory=True,
            host=args.host,
            port=args.port,
        )
        return 0
    if command == "key-create":
        try:
            key = composition.create_api_key(database_url, args.name, args.right)
        except DuplicateKey:
            print(
                f"[FAIL] a key called '{args.name}' already exists; revoke it first",
                file=sys.stderr,
            )
            return 1
        print(f"Key for '{args.name}' ({args.right}). Copy it now, it cannot be shown again:\n")
        print(key)
        return 0
    if command == "keys":
        for info in composition.list_api_keys(database_url):
            used = f"{info.last_used_at:%Y-%m-%d %H:%M}" if info.last_used_at else "never"
            state = "revoked" if info.revoked else "active"
            print(f"{info.name:24} {','.join(info.scopes):10} {state:8} last used: {used}")
        return 0
    if command == "webhooks":
        found = composition.list_webhooks(database_url)
        for hook in found:
            state = "active" if hook.active else f"OFF ({hook.disabled_reason})"
            wanted = ",".join(hook.events) or "all events"
            print(f"{hook.id}  {hook.key_name:20} {state:10} {wanted}  {_host(hook.url)}")
        print(f"{len(found)} webhook(s)" if found else "no webhooks registered")
        return 0
    if command == "webhook-disable":
        done = composition.disable_webhook(database_url, args.id, "Disabled by the owner.")
        print("disabled" if done else "no active webhook with that id")
        return 0 if done else 1
    if command == "spec":
        try:
            print(composition.publishing_spec(database_url, _env(), args.platform, args.fmt))
        except ApiError as exc:
            print(f"[FAIL] {exc.message}", file=sys.stderr)
            return 1
        return 0
    if command == "key-revoke":
        done = composition.revoke_api_key(database_url, args.name)
        print("revoked" if done else f"no active key called '{args.name}'")
        return 0 if done else 1
    try:
        post = composition.approve_api_post(database_url, _env(), args.post_key)
    except ApiError as exc:
        print(f"[FAIL] {exc.message}", file=sys.stderr)
        for problem in exc.problems:
            print(f"  {problem.path}: {problem.message}", file=sys.stderr)
        return 1
    print(f"{post.post_key}: {post.summary}")
    return 0


def _review(args: argparse.Namespace) -> int:
    from datetime import date

    from dk_publishing.adapters.clock import SystemClock
    from dk_publishing.domain.timezones import utc_to_berlin

    if args.review_command == "init":
        # The raw environment, like `init`: dk.json is what gets written.
        path, made = composition.init_review(
            composition.environment(),
            args.base_url,
            rotate=args.rotate,
            admin_login_url=args.admin_login_url,
            allow_emails=args.allow_email,
        )
        verb = "made a new secret" if made else "kept the existing secret"
        print(f"[did] {verb} and saved the review page address in {path} (the secret is not shown)")
        print("Next: make deploy-secrets   (sends it to the server), then `dk review link` there.")
        return 0
    make = composition.review_link_maker(_env())
    if make is None:
        print(
            "[FAIL] The review page is off: dk.json has no usable review.secret and "
            "review.public_base_url. Run `dk review init --base-url https://...` on your Mac "
            "and `make deploy-secrets`.",
            file=sys.stderr,
        )
        return 1
    try:
        day = (
            date.fromisoformat(args.day) if args.day else utc_to_berlin(SystemClock().now()).date()
        )
    except ValueError:
        print("[FAIL] --day must look like 2026-10-14", file=sys.stderr)
        return 2
    print(make(day))
    print(
        "Valid for 24 hours. Opening it signs you in on that device for 12 hours.", file=sys.stderr
    )
    return 0


def _alerts(database_url: str, what: str) -> int:
    from dk_publishing.application.ports import NotifyError
    from dk_publishing.application.use_cases.alerts import send_alerts, send_digest

    try:
        notifier = composition.build_notifier(_env())
    except ConfigError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    if notifier is None:
        print("TELEGRAM_CREDENTIALS_FILE is not set; run `make telegram-init`", file=sys.stderr)
        return 1
    services = composition.build_alert_services(database_url)
    try:
        if what == "digest":
            sent = send_digest(services, notifier, composition.credential_warnings(_env()))
            print("sent the digest" if sent else "today's digest was already sent")
        else:
            report = send_alerts(services, notifier)
            print(f"sent {report.sent} alert(s)")
            for problem in report.failed:
                print(f"[FAIL] {problem}", file=sys.stderr)
            return 1 if report.failed else 0
    except NotifyError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    return 0


def _init() -> int:
    # The raw environment, not _env(): the file this creates may be the one DK_CONFIG_FILE names.
    path, created = composition.init_config(os.environ)
    if not created:
        print(f"{path} already exists; left it alone")
        return 0
    print(f"[did] created {path} (owner-only, outside the repo)")
    print("Fill it in following README.md, then run: make check-setup")
    if not os.environ.get("DK_CONFIG_FILE", "").strip():
        print(f"Also add this line to .env:  DK_CONFIG_FILE={path}")
    return 0


def _check_setup() -> int:
    report = composition.check_setup_report(_env())
    print("\n".join(report.lines))
    if report.problems:
        print(f"\n{report.problems} problem(s) above need fixing.")
    return 1 if report.problems else 0


def _live_test(args: argparse.Namespace) -> int:
    result = composition.live_test(
        args.platform, _env(), text=args.text, video=args.video, confirmed=args.yes
    )
    print("\n".join(result.lines))
    return 0 if result.ok or not args.yes else 1
