"""Telegram delivery, the credentials file and the one-time setup (`dk telegram ...`).

The bot token is part of every request URL, so no exception or log line may carry a URL: every
failure is turned into a short message that names the problem, never the address.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from dk_publishing.adapters.config.platforms import ConfigError
from dk_publishing.adapters.config.secrets_file import SecretsFile, split_ref
from dk_publishing.application.ports import NotifyError

API = "https://api.telegram.org"
DEFAULT_PATH = Path("~/.config/dk-publishing/telegram.json")
MAX_TEXT = 4096
TIMEOUT = httpx.Timeout(10.0)


class TelegramCredentials:
    def __init__(self, path: Path | str) -> None:
        self._file = SecretsFile(path, what="Telegram credentials")
        self.path = self._file.path

    def load(self) -> dict[str, Any]:
        return self._file.read()

    def update(self, values: Mapping[str, Any]) -> None:
        self._file.update(values)

    def group(self, transport: httpx.BaseTransport | None = None) -> TelegramGroup | None:
        """The hand-over group (ADR 0027), or None when no group_chat_id is filled in."""
        data = self.load()
        token = str(data.get("bot_token") or "").strip()
        chat = str(data.get("group_chat_id") or "").strip()
        if not chat:
            return None
        if not token:
            raise ConfigError(f"{self.path} has a group_chat_id but no bot_token")
        topics = data.get("group_topics") or {}
        return TelegramGroup(
            token,
            chat,
            topics={str(k): int(v) for k, v in topics.items() if str(v).lstrip("-").isdigit()},
            transport=transport,
        )

    def notifier(self, transport: httpx.BaseTransport | None = None) -> TelegramNotifier:
        data = self.load()
        token, chat = (
            str(data.get("bot_token") or "").strip(),
            str(data.get("chat_id") or "").strip(),
        )
        if not token or not chat:
            raise ConfigError(
                f"{self.path} needs bot_token and chat_id; run `make telegram-init` for the steps"
            )
        return TelegramNotifier(token, chat, transport=transport)


def write_template(path: Path) -> bool:
    """Create the credentials file with owner-only permissions. False if it exists."""
    path = path.expanduser()
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    template = {
        "_help": (
            "Keep this file OUTSIDE the git repository. Telegram > @BotFather > /newbot, paste "
            "the token below, send your new bot any message, then run `make telegram-chat`; it "
            "fills in chat_id."
        ),
        "bot_token": "",
        "chat_id": "",
    }
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump(template, handle, indent=2)
        handle.write("\n")
    return True


def _call(
    token: str, method: str, payload: Mapping[str, Any], transport: httpx.BaseTransport | None
) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport) as client:
            response = client.post(f"{API}/bot{token}/{method}", json=dict(payload))
    except httpx.HTTPError as exc:
        raise NotifyError(f"could not reach Telegram ({type(exc).__name__})") from None
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code == 200 and body.get("ok"):
        result = body.get("result")
        return result if isinstance(result, dict) else {"items": result}
    description = str(body.get("description") or response.reason_phrase)[:200]
    if response.status_code == 429:
        wait = (body.get("parameters") or {}).get("retry_after")
        raise NotifyError(f"Telegram asked us to slow down (retry in {wait}s)")
    if response.status_code in (401, 404):
        raise NotifyError("Telegram refused the bot token; check bot_token in the credentials file")
    raise NotifyError(f"Telegram said {response.status_code}: {description}")


MAX_VIDEO_BYTES = 49 * 1024 * 1024  # Telegram bots may send files up to 50 MB
MAX_CAPTION = 1024
MAX_PHOTO_BYTES = 10 * 1024 * 1024  # Telegram bots may send photos up to 10 MB
MAX_ALBUM = 10
UPLOAD_TIMEOUT = httpx.Timeout(120.0, connect=10.0)


def _upload(
    token: str,
    method: str,
    data: Mapping[str, Any],
    files: Mapping[str, Any],
    transport: httpx.BaseTransport | None,
) -> Any:
    try:
        with httpx.Client(timeout=UPLOAD_TIMEOUT, transport=transport) as client:
            response = client.post(f"{API}/bot{token}/{method}", data=dict(data), files=dict(files))
    except httpx.HTTPError as exc:
        raise NotifyError(f"could not send the file to Telegram ({type(exc).__name__})") from None
    if response.status_code == 200:
        try:
            return response.json().get("result")
        except ValueError:
            return None
    try:
        description = str(response.json().get("description") or response.reason_phrase)[:200]
    except ValueError:
        description = response.reason_phrase
    raise NotifyError(f"Telegram said {response.status_code}: {description}")


class TelegramNotifier:
    def __init__(
        self, token: str, chat_id: str, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._token, self._chat, self._transport = token, chat_id, transport

    def send(self, text: str) -> None:
        if len(text) > MAX_TEXT:
            text = text[: MAX_TEXT - 1] + "…"
        _call(
            self._token,
            "sendMessage",
            {
                "chat_id": self._chat,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            self._transport,
        )

    def send_video(self, path: str, caption: str) -> None:
        file = Path(path)
        if not file.is_file():
            raise NotifyError(f"the video {file.name} is missing")
        if file.stat().st_size > MAX_VIDEO_BYTES:
            raise NotifyError(f"{file.name} is over Telegram's 50 MB limit")
        with file.open("rb") as handle:
            _upload(
                self._token,
                "sendVideo",
                {
                    "chat_id": self._chat,
                    "caption": caption[:MAX_CAPTION],
                    "parse_mode": "HTML",
                    "supports_streaming": "true",
                },
                {"video": (file.name, handle, "video/mp4")},
                self._transport,
            )

    def send_photos(self, paths: Sequence[str], caption: str) -> None:
        files = [Path(p) for p in paths]
        if not files or len(files) > MAX_ALBUM:
            raise NotifyError(f"an album needs 1 to {MAX_ALBUM} images, got {len(files)}")
        for file in files:
            if not file.is_file():
                raise NotifyError(f"the image {file.name} is missing")
            if file.stat().st_size > MAX_PHOTO_BYTES:
                raise NotifyError(f"{file.name} is over Telegram's 10 MB photo limit")
        handles = [file.open("rb") for file in files]
        try:
            if len(files) == 1:
                _upload(
                    self._token,
                    "sendPhoto",
                    {"chat_id": self._chat, "caption": caption[:MAX_CAPTION], "parse_mode": "HTML"},
                    {"photo": (files[0].name, handles[0])},
                    self._transport,
                )
                return
            media = [
                {
                    "type": "photo",
                    "media": f"attach://p{i}",
                    **({"caption": caption[:MAX_CAPTION], "parse_mode": "HTML"} if i == 0 else {}),
                }
                for i in range(len(files))
            ]
            _upload(
                self._token,
                "sendMediaGroup",
                {"chat_id": self._chat, "media": json.dumps(media)},
                {f"p{i}": (f.name, h) for i, (f, h) in enumerate(zip(files, handles, strict=True))},
                self._transport,
            )
        finally:
            for handle in handles:
                handle.close()

    def identity(self) -> str:
        return str(_call(self._token, "getMe", {}, self._transport).get("username") or "?")


def _message_id(result: Any) -> int:
    """The id of the (first) message Telegram created."""
    if isinstance(result, list):
        result = result[0] if result else {}
    if isinstance(result, dict) and "items" in result:
        items = result["items"]
        result = items[0] if isinstance(items, list) and items else {}
    if isinstance(result, dict) and isinstance(result.get("message_id"), int):
        return int(result["message_id"])
    raise NotifyError("Telegram did not say which message it created")


Buttons = Sequence[Sequence[Mapping[str, Any]]]  # rows of Telegram inline buttons


class TelegramGroup:
    """The group where posts are handed to people (ADR 0027). Plain Telegram calls; what a card
    looks like is decided by the hand-over adapter, not here. `topics` maps a platform key to its
    forum topic; a platform without one goes to the group's main chat."""

    def __init__(
        self,
        token: str,
        chat_id: str,
        *,
        topics: Mapping[str, int] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._token, self.chat_id, self._transport = token, chat_id, transport
        self.topics = dict(topics or {})

    def _call(self, method: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        return _call(self._token, method, payload, self._transport)

    def _where(self, thread: int | None) -> dict[str, Any]:
        return {"chat_id": self.chat_id, **({"message_thread_id": thread} if thread else {})}

    def send_text(
        self,
        html: str,
        *,
        thread: int | None = None,
        buttons: Buttons | None = None,
        reply_to: int | None = None,
    ) -> int:
        payload: dict[str, Any] = {
            **self._where(thread),
            "text": html,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [list(row) for row in buttons]}
        if reply_to:
            payload["reply_parameters"] = {
                "message_id": reply_to,
                "allow_sending_without_reply": True,
            }
        return _message_id(self._call("sendMessage", payload))

    def edit(self, message_id: int, html: str, buttons: Buttons | None) -> None:
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "message_id": message_id,
            "text": html,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
            "reply_markup": {"inline_keyboard": [list(row) for row in buttons or []]},
        }
        try:
            self._call("editMessageText", payload)
        except NotifyError as exc:
            if "message is not modified" not in str(exc):
                raise

    def send_video(self, path: str, caption: str, *, thread: int | None = None) -> int:
        file = Path(path)
        if not file.is_file():
            raise NotifyError(f"the video {file.name} is missing")
        if file.stat().st_size > MAX_VIDEO_BYTES:
            raise NotifyError(f"{file.name} is over Telegram's 50 MB limit")
        with file.open("rb") as handle:
            result = _upload(
                self._token,
                "sendVideo",
                {
                    **self._where(thread),
                    "caption": caption[:MAX_CAPTION],
                    "parse_mode": "HTML",
                    "supports_streaming": "true",
                },
                {"video": (file.name, handle, "video/mp4")},
                self._transport,
            )
        return _message_id(result)

    def send_photos(self, paths: Sequence[str], caption: str, *, thread: int | None = None) -> int:
        files = [Path(p) for p in paths]
        if not files or len(files) > MAX_ALBUM:
            raise NotifyError(f"an album needs 1 to {MAX_ALBUM} images, got {len(files)}")
        for file in files:
            if not file.is_file():
                raise NotifyError(f"the image {file.name} is missing")
            if file.stat().st_size > MAX_PHOTO_BYTES:
                raise NotifyError(f"{file.name} is over Telegram's 10 MB photo limit")
        handles = [file.open("rb") for file in files]
        where = {k: str(v) for k, v in self._where(thread).items()}
        try:
            if len(files) == 1:
                result = _upload(
                    self._token,
                    "sendPhoto",
                    {**where, "caption": caption[:MAX_CAPTION], "parse_mode": "HTML"},
                    {"photo": (files[0].name, handles[0])},
                    self._transport,
                )
            else:
                media = [
                    {
                        "type": "photo",
                        "media": f"attach://p{i}",
                        **(
                            {"caption": caption[:MAX_CAPTION], "parse_mode": "HTML"}
                            if i == 0
                            else {}
                        ),
                    }
                    for i in range(len(files))
                ]
                result = _upload(
                    self._token,
                    "sendMediaGroup",
                    {**where, "media": json.dumps(media)},
                    {
                        f"p{i}": (f.name, h)
                        for i, (f, h) in enumerate(zip(files, handles, strict=True))
                    },
                    self._transport,
                )
        finally:
            for handle in handles:
                handle.close()
        return _message_id(result)

    def updates(self) -> list[dict[str, Any]]:
        """Taps on buttons waiting for us. Telegram keeps them until `forget` (or 24 hours)."""
        result = self._call("getUpdates", {"timeout": 0, "limit": 50})
        return [u for u in result.get("items") or [] if isinstance(u, dict)]

    def forget(self, update_id: int) -> None:
        self._call("getUpdates", {"offset": update_id + 1, "limit": 1, "timeout": 0})

    def answer(self, query_id: str, text: str) -> None:
        # Too late to answer (the person already saw the card change) is harmless.
        with contextlib.suppress(NotifyError):
            self._call("answerCallbackQuery", {"callback_query_id": query_id, "text": text[:200]})

    def create_topic(self, name: str, color: int) -> int:
        result = self._call(
            "createForumTopic", {"chat_id": self.chat_id, "name": name[:128], "icon_color": color}
        )
        thread = result.get("message_thread_id")
        if not isinstance(thread, int):
            raise NotifyError("Telegram did not return the new topic's id")
        return thread

    def pin(self, message_id: int) -> None:
        self._call(
            "pinChatMessage",
            {"chat_id": self.chat_id, "message_id": message_id, "disable_notification": True},
        )

    def describe(self) -> dict[str, Any]:
        """Title, whether topics are on, and what the bot may do there."""
        chat = self._call("getChat", {"chat_id": self.chat_id})
        me = self._call("getMe", {})
        member = self._call("getChatMember", {"chat_id": self.chat_id, "user_id": me.get("id")})
        return {
            "title": str(chat.get("title") or "?"),
            "forum": bool(chat.get("is_forum")),
            "admin": member.get("status") in ("administrator", "creator"),
            "topics": bool(member.get("can_manage_topics")) or member.get("status") == "creator",
            "pin": bool(member.get("can_pin_messages")) or member.get("status") == "creator",
            "bot": str(me.get("username") or "?"),
        }


_STEPS = (
    "1. In Telegram open @BotFather, send /newbot and follow the questions.\n"
    "2. Paste the token it gives you into telegram.bot_token in {file}.\n"
    "3. Open your new bot and send it any message (for example: hi).\n"
    "4. Run: make telegram-chat"
)


@dataclass
class SetupResult:
    ok: bool
    lines: list[str]


def run_setup(
    command: str, path: Path | str, *, transport: httpx.BaseTransport | None = None
) -> SetupResult:
    """`init` makes the file, `chat` finds your chat id, `check` tests the bot, `test` messages."""
    credentials = TelegramCredentials(path)
    if command == "init":
        if split_ref(path)[1] is not None:
            return SetupResult(True, [_STEPS.format(file=credentials.path)])
        if write_template(credentials.path):
            return SetupResult(
                True,
                [f"[did]  created {credentials.path} (owner-only, outside the repo)", _STEPS],
            )
        return SetupResult(True, [f"{credentials.path} already exists; left it alone"])
    data = credentials.load()
    token = str(data.get("bot_token") or "").strip()
    if not token:
        return SetupResult(False, [f"[FAIL] bot_token is empty in {credentials.path}"])
    try:
        if command == "chat":
            return _find_chat(credentials, token, transport)
        notifier = credentials.notifier(transport)
        lines = [f"[ok]   the bot @{notifier.identity()} accepts the token"]
        if command == "test":
            notifier.send("✅ <b>DK Publishing</b>: Telegram alerts are connected.")
            lines.append("[ok]   sent a test message; check your Telegram")
        group = check_group(path, transport=transport) if command == "check" else []
        lines += group
        return SetupResult(not any(g.startswith("[FAIL]") for g in group), lines)
    except (NotifyError, ConfigError) as exc:
        return SetupResult(False, [f"[FAIL] {exc}"])


def _find_chat(
    credentials: TelegramCredentials, token: str, transport: httpx.BaseTransport | None
) -> SetupResult:
    result = _call(token, "getUpdates", {"limit": 20}, transport)
    chats: dict[str, str] = {}
    for update in result.get("items") or []:
        chat = (update.get("message") or {}).get("chat") or {}
        if chat.get("type") == "private" and "id" in chat:
            chats[str(chat["id"])] = str(chat.get("first_name") or chat.get("username") or "you")
    if not chats:
        return SetupResult(
            False, ["[FAIL] no messages found; open your bot, send it 'hi', then run this again"]
        )
    chat_id, name = list(chats.items())[-1]
    credentials.update({"chat_id": chat_id})
    return SetupResult(True, [f"[ok]   saved the chat with {name}", "Now run: make telegram-test"])


def ping_heartbeat(url: str, *, transport: httpx.BaseTransport | None = None) -> bool:
    """Tell the external dead-man's-switch monitor we are alive. Never raises; False on failure."""
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=True) as client:
            return client.get(url).is_success
    except httpx.HTTPError:
        return False


@dataclass(frozen=True, slots=True)
class TopicSpec:
    key: str  # the platform key the topic is saved under
    name: str  # what people see: an emoji and the platform's name
    color: int  # one of Telegram's six topic colours


_GROUP_STEPS = (
    "1. In Telegram create a group, e.g. 'DK Posting', with the people who post by hand.\n"
    "2. Group settings > Topics: switch it ON (one topic per platform keeps things tidy).\n"
    "3. Add your bot to the group and make it an admin with 'Manage topics' and 'Pin messages'.\n"
    "4. In the group, send: /start (or any message mentioning the bot).\n"
    "5. Run: make telegram-group"
)


def setup_group(
    path: Path | str,
    topics: Sequence[TopicSpec],
    welcome: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> SetupResult:
    """Find the hand-over group, check what the bot may do there, make one topic per platform and
    pin a short guide. Safe to run again: it only adds what is missing."""
    credentials = TelegramCredentials(path)
    data = credentials.load()
    token = str(data.get("bot_token") or "").strip()
    if not token:
        return SetupResult(
            False, ["[FAIL] bot_token is empty; set up the bot first (make telegram-init)"]
        )
    lines: list[str] = []
    try:
        chat_id = str(data.get("group_chat_id") or "").strip()
        if not chat_id:
            found = _find_group(token, transport)
            if found is None:
                return SetupResult(False, ["[FAIL] no group found yet. Steps:", _GROUP_STEPS])
            chat_id, title = found
            credentials.update({"group_chat_id": chat_id})
            lines.append(f"[did]  saved the group '{title}'")
        group = credentials.group(transport)
        if group is None:
            raise ConfigError("the group id was not saved")
        info = group.describe()
        lines.append(f"[ok]   @{info['bot']} is in '{info['title']}'")
        if not info["admin"]:
            lines.append("[warn] the bot is not an admin there: make it one (Manage topics, Pin)")
        saved = dict(group.topics)
        if not info["forum"]:
            lines.append(
                "[warn] Topics are off in this group, so every platform shares one chat. "
                "Switch Topics on in the group settings and run this again."
            )
        elif not info["topics"]:
            lines.append("[warn] the bot may not manage topics; give it that admin right")
        else:
            for spec in topics:
                if spec.key in saved:
                    continue
                saved[spec.key] = group.create_topic(spec.name, spec.color)
                lines.append(f"[did]  created the topic {spec.name}")
            credentials.update({"group_topics": saved})
        if not data.get("group_welcome_id"):
            message = group.send_text(welcome)
            credentials.update({"group_welcome_id": message})
            if info["pin"]:
                group.pin(message)
            lines.append(
                "[did]  posted the how-to message" + (" and pinned it" if info["pin"] else "")
            )
        lines.append("Next: make telegram-group-test (a sample card), then make deploy-secrets")
        return SetupResult(True, lines)
    except (NotifyError, ConfigError) as exc:
        return SetupResult(False, [*lines, f"[FAIL] {exc}"])


def _find_group(token: str, transport: httpx.BaseTransport | None) -> tuple[str, str] | None:
    result = _call(
        token,
        "getUpdates",
        {"limit": 100, "allowed_updates": ["message", "my_chat_member", "callback_query"]},
        transport,
    )
    found: dict[str, str] = {}
    for update in result.get("items") or []:
        for kind in ("message", "my_chat_member"):
            event = update.get(kind) or {}
            chat = event.get("chat") or {}
            if chat.get("type") in ("group", "supergroup") and "id" in chat:
                found[str(chat["id"])] = str(chat.get("title") or "the group")
            moved = event.get("migrate_to_chat_id")
            if moved:  # topics turned the group into a supergroup with a new id
                found.pop(str(chat.get("id")), None)
                found[str(moved)] = str(chat.get("title") or "the group")
    supergroups = [(k, v) for k, v in found.items() if k.startswith("-100")]
    pick = supergroups or list(found.items())
    return pick[-1] if pick else None


def check_group(path: Path | str, *, transport: httpx.BaseTransport | None = None) -> list[str]:
    """`check-setup` lines for the hand-over group; empty when no group is configured."""
    try:
        group = TelegramCredentials(path).group(transport)
        if group is None:
            return []
        info = group.describe()
    except (NotifyError, ConfigError) as exc:
        return [f"[FAIL] telegram group: {exc}"]
    line = f"[ok]   telegram group '{info['title']}': {len(group.topics)} topic(s)"
    if not info["admin"]:
        return [line, "[warn] telegram group: the bot is not an admin there"]
    return [line]
