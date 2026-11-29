from __future__ import annotations

import json
import stat
from pathlib import Path

import httpx
import pytest

from dk_publishing import composition
from dk_publishing.adapters.config.platforms import ConfigError
from dk_publishing.adapters.notify.telegram import (
    TelegramCredentials,
    TelegramGroup,
    TelegramNotifier,
    TopicSpec,
    check_group,
    ping_heartbeat,
    run_setup,
    setup_group,
    write_template,
)
from dk_publishing.application.ports import NotifyError

TOKEN = "123456:ABC-secret-token-value"


class Bot:
    """A Telegram that answers from a script and remembers what it was asked."""

    def __init__(self, *replies: httpx.Response | Exception) -> None:
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def ok(result: object = True) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def test_a_message_is_posted_as_html_to_the_right_chat() -> None:
    bot = Bot(ok({}))
    TelegramNotifier(TOKEN, "42", transport=bot.transport).send("<b>hi</b>")
    [request] = bot.requests
    assert request.url.path == f"/bot{TOKEN}/sendMessage"
    body = json.loads(request.content)
    assert body["chat_id"] == "42" and body["parse_mode"] == "HTML" and body["text"] == "<b>hi</b>"


def test_long_text_is_cut_to_what_telegram_accepts() -> None:
    bot = Bot(ok({}))
    TelegramNotifier(TOKEN, "42", transport=bot.transport).send("x" * 5000)
    text = json.loads(bot.requests[0].content)["text"]
    assert len(text) == 4096 and text.endswith("…")


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (
            httpx.Response(401, json={"ok": False, "description": "Unauthorized"}),
            "refused the bot token",
        ),
        (httpx.Response(404, json={"ok": False}), "refused the bot token"),
        (
            httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 7}}),
            "retry in 7s",
        ),
        (
            httpx.Response(400, json={"ok": False, "description": "chat not found"}),
            "chat not found",
        ),
        (httpx.Response(502, text="<html>bad gateway"), "502"),
    ],
)
def test_telegram_errors_become_one_explained_failure(reply: httpx.Response, words: str) -> None:
    with pytest.raises(NotifyError, match=words):
        TelegramNotifier(TOKEN, "42", transport=Bot(reply).transport).send("x")


def test_a_network_failure_never_leaks_the_token() -> None:
    bot = Bot(
        httpx.ConnectError(f"cannot connect to https://api.telegram.org/bot{TOKEN}/sendMessage")
    )
    with pytest.raises(NotifyError) as caught:
        TelegramNotifier(TOKEN, "42", transport=bot.transport).send("x")
    assert TOKEN not in str(caught.value) and "ConnectError" in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_the_template_is_private_and_never_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "d" / "telegram.json"
    assert write_template(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_text('{"bot_token": "mine"}')
    assert not write_template(path) and "mine" in path.read_text()


def test_a_file_without_both_values_is_explained(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    write_template(path)
    with pytest.raises(ConfigError, match="needs bot_token and chat_id"):
        TelegramCredentials(path).notifier()
    path.write_text("{nope")
    with pytest.raises(ConfigError, match="not valid JSON"):
        TelegramCredentials(path).load()
    path.write_text("[]")
    with pytest.raises(ConfigError, match="JSON object"):
        TelegramCredentials(path).load()
    with pytest.raises(ConfigError, match="cannot read"):
        TelegramCredentials(tmp_path / "none.json").load()


def test_setup_init_then_chat_then_check_then_test(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    first = run_setup("init", path)
    assert first.ok and "@BotFather" in "\n".join(first.lines)
    assert "already exists" in run_setup("init", path).lines[0]

    empty = run_setup("check", path)
    assert not empty.ok and "bot_token is empty" in empty.lines[0]

    path.write_text(json.dumps({"bot_token": TOKEN, "chat_id": ""}))
    updates = ok(
        [
            {"message": {"chat": {"id": -100, "type": "group", "first_name": "g"}}},
            {"message": {"chat": {"id": 42, "type": "private", "first_name": "Shadman"}}},
        ]
    )
    found = run_setup("chat", path, transport=Bot(updates).transport)
    assert found.ok and "Shadman" in found.lines[0]
    assert json.loads(path.read_text())["chat_id"] == "42"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    bot = Bot(ok({"username": "dk_bot"}), ok({"username": "dk_bot"}), ok({}))
    assert run_setup("check", path, transport=bot.transport).lines == [
        "[ok]   the bot @dk_bot accepts the token"
    ]
    tested = run_setup("test", path, transport=bot.transport)
    assert tested.ok and "sent a test message" in tested.lines[-1]


def test_chat_with_no_messages_tells_you_what_to_do(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"bot_token": TOKEN}))
    result = run_setup("chat", path, transport=Bot(ok([])).transport)
    assert not result.ok and "send it 'hi'" in result.lines[0]


def test_setup_reports_a_bad_token_not_a_traceback(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"bot_token": TOKEN, "chat_id": "1"}))
    result = run_setup("check", path, transport=Bot(httpx.Response(401, json={})).transport)
    assert not result.ok and TOKEN not in "".join(result.lines)


def test_the_heartbeat_ping_never_raises() -> None:
    assert ping_heartbeat("https://hc.example/ping", transport=Bot(httpx.Response(200)).transport)
    assert not ping_heartbeat(
        "https://hc.example/ping", transport=Bot(httpx.Response(500)).transport
    )
    assert not ping_heartbeat(
        "https://hc.example/ping", transport=Bot(httpx.ConnectError("x")).transport
    )


def test_without_configuration_there_is_no_notifier_and_no_heartbeat() -> None:
    assert composition.build_notifier({}) is None
    assert composition.ping_alive({}) is None
    assert composition.credential_warnings({}) == []


def test_a_configured_notifier_is_built_from_the_file(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"bot_token": TOKEN, "chat_id": "1"}))
    assert composition.build_notifier({"TELEGRAM_CREDENTIALS_FILE": str(path)}) is not None
    path.write_text(json.dumps({"bot_token": "", "chat_id": ""}))
    with pytest.raises(ConfigError):
        composition.build_notifier({"TELEGRAM_CREDENTIALS_FILE": str(path)})


def test_an_expiring_token_becomes_a_digest_warning(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    path = tmp_path / "meta.json"
    soon = (datetime.now(UTC) + timedelta(days=3, hours=1)).isoformat()
    path.write_text(json.dumps({"threads": {"access_token": "t", "expires_at": soon}}))
    [warning] = composition.credential_warnings({"META_CREDENTIALS_FILE": str(path)})
    assert "expires in 3 days" in warning and "meta-refresh" in warning
    later = (datetime.now(UTC) + timedelta(days=40)).isoformat()
    path.write_text(json.dumps({"threads": {"access_token": "t", "expires_at": later}}))
    assert composition.credential_warnings({"META_CREDENTIALS_FILE": str(path)}) == []
    gone = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    path.write_text(json.dumps({"threads": {"access_token": "t", "expires_at": gone}}))
    assert "has expired" in composition.credential_warnings({"META_CREDENTIALS_FILE": str(path)})[0]


# --- the hand-over group (ADR 0027) --------------------------------------------------------


class Routed:
    """A Telegram that answers per method and remembers every call."""

    def __init__(self, answers: dict[str, list[httpx.Response]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, object]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body: dict[str, object] = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            body = json.loads(request.content)
        self.calls.append((method, body))
        queue = self.answers.get(method) or [ok({})]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def called(self, method: str) -> list[dict[str, object]]:
        return [body for name, body in self.calls if name == method]


ADMIN = {"status": "administrator", "can_manage_topics": True, "can_pin_messages": True}


def group_file(tmp_path: Path, **more: object) -> Path:
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"bot_token": TOKEN, "chat_id": "42", **more}))
    return path


def test_without_a_group_id_there_is_no_group(tmp_path: Path) -> None:
    assert TelegramCredentials(group_file(tmp_path)).group() is None
    path = tmp_path / "half.json"
    path.write_text(json.dumps({"group_chat_id": "-100"}))
    with pytest.raises(ConfigError):
        TelegramCredentials(path).group()


def test_a_group_message_goes_to_its_topic_with_buttons_and_a_reply(tmp_path: Path) -> None:
    bot = Routed({"sendMessage": [ok({"message_id": 9})]})
    group = TelegramCredentials(
        group_file(tmp_path, group_chat_id="-100", group_topics={"a": 3, "b": "x"})
    ).group(httpx.MockTransport(bot))
    assert group is not None and group.topics == {"a": 3}  # a broken value is ignored
    buttons = [[{"text": "✅", "callback_data": "posted:v"}]]
    assert group.send_text("<b>x</b>", thread=3, buttons=buttons, reply_to=5) == 9
    [body] = bot.called("sendMessage")
    assert body["chat_id"] == "-100" and body["message_thread_id"] == 3
    assert body["reply_markup"] == {"inline_keyboard": buttons}
    assert body["reply_parameters"] == {"message_id": 5, "allow_sending_without_reply": True}


def test_group_files_taps_and_edits(tmp_path: Path) -> None:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"p")
    bot = Routed(
        {
            "sendVideo": [ok({"message_id": 1})],
            "sendMediaGroup": [ok([{"message_id": 2}, {"message_id": 3}])],
            "sendPhoto": [ok({"message_id": 4})],
            "getUpdates": [ok([{"update_id": 7, "callback_query": {}}])],
            "editMessageText": [
                httpx.Response(400, json={"ok": False, "description": "message is not modified"})
            ],
            "answerCallbackQuery": [httpx.Response(400, json={"ok": False})],
            "createForumTopic": [ok({"message_thread_id": 11})],
        }
    )
    group = TelegramGroup(TOKEN, "-100", transport=httpx.MockTransport(bot))
    assert group.send_video(str(video), "c", thread=2) == 1
    assert group.send_photos([str(photo), str(photo)], "c") == 2
    assert group.send_photos([str(photo)], "c") == 4
    assert group.updates() == [{"update_id": 7, "callback_query": {}}]
    group.forget(7)
    assert bot.called("getUpdates")[-1]["offset"] == 8
    group.edit(1, "same", None)  # "not modified" is not an error
    group.answer("q", "late")  # too late to answer is not an error
    assert group.create_topic("📸 X", 7322096) == 11
    with pytest.raises(NotifyError):
        group.send_video(str(tmp_path / "missing.mp4"), "c")


def test_setting_up_the_group_finds_it_makes_topics_and_pins_the_how_to(tmp_path: Path) -> None:
    path = group_file(tmp_path)
    updates = [
        {"update_id": 1, "message": {"chat": {"id": 42, "type": "private"}}},
        {
            "update_id": 2,
            "message": {
                "chat": {"id": -5, "type": "group", "title": "DK"},
                "migrate_to_chat_id": -1009,
            },
        },
    ]
    bot = Routed(
        {
            "getUpdates": [ok(updates)],
            "getChat": [ok({"title": "DK Posting", "is_forum": True})],
            "getMe": [ok({"id": 77, "username": "dk_bot"})],
            "getChatMember": [ok(ADMIN)],
            "createForumTopic": [ok({"message_thread_id": 3}), ok({"message_thread_id": 4})],
            "sendMessage": [ok({"message_id": 50})],
        }
    )
    specs = [TopicSpec("a", "A", 7322096), TopicSpec("b", "B", 16766590)]
    result = setup_group(path, specs, "welcome", transport=httpx.MockTransport(bot))
    assert result.ok, result.lines
    saved = json.loads(path.read_text())
    assert saved["group_chat_id"] == "-1009"  # the supergroup the old group became
    assert saved["group_topics"] == {"a": 3, "b": 4} and saved["group_welcome_id"] == 50
    assert bot.called("pinChatMessage")[0]["message_id"] == 50
    assert bot.called("getUpdates")[0]["allowed_updates"] == [
        "message",
        "my_chat_member",
        "callback_query",
    ]

    again = Routed(
        {
            "getChat": [ok({"title": "DK Posting", "is_forum": True})],
            "getMe": [ok({"id": 77})],
            "getChatMember": [ok(ADMIN)],
        }
    )
    assert setup_group(path, specs, "welcome", transport=httpx.MockTransport(again)).ok
    assert again.called("createForumTopic") == [] and again.called("sendMessage") == []


def test_group_setup_explains_what_is_missing(tmp_path: Path) -> None:
    nothing = Routed({"getUpdates": [ok([])]})
    result = setup_group(group_file(tmp_path), [], "w", transport=httpx.MockTransport(nothing))
    assert not result.ok and "Topics" in "\n".join(result.lines)

    plain = Routed(
        {
            "getChat": [ok({"title": "G", "is_forum": False})],
            "getMe": [ok({"id": 1})],
            "getChatMember": [ok({"status": "member"})],
            "sendMessage": [ok({"message_id": 5})],
        }
    )
    path = group_file(tmp_path, group_chat_id="-100")
    result = setup_group(path, [TopicSpec("a", "A", 1)], "w", transport=httpx.MockTransport(plain))
    text = "\n".join(result.lines)
    assert result.ok and "not an admin" in text and "Topics are off" in text
    assert plain.called("pinChatMessage") == []

    empty = tmp_path / "e.json"
    empty.write_text("{}")
    assert not setup_group(empty, [], "w").ok


def test_check_setup_reports_the_group(tmp_path: Path) -> None:
    assert check_group(group_file(tmp_path)) == []
    path = group_file(tmp_path, group_chat_id="-100", group_topics={"a": 1})
    fine = Routed(
        {
            "getChat": [ok({"title": "DK Posting"})],
            "getMe": [ok({"id": 1})],
            "getChatMember": [ok({"status": "member"})],
        }
    )
    lines = check_group(path, transport=httpx.MockTransport(fine))
    assert "telegram group 'DK Posting': 1 topic(s)" in lines[0] and "not an admin" in lines[1]
    gone = Routed({"getChat": [httpx.Response(400, json={"ok": False, "description": "gone"})]})
    assert check_group(path, transport=httpx.MockTransport(gone))[0].startswith("[FAIL]")
    result = run_setup("check", path, transport=httpx.MockTransport(gone))
    assert not result.ok


def test_the_group_commands_send_sample_cards_to_each_topic(tmp_path: Path) -> None:
    config = tmp_path / "platforms.yaml"
    config.write_text("platforms:\n  instagram: {mode: dry_run}\n  x: {mode: off}\n")
    env = {"TELEGRAM_CREDENTIALS_FILE": str(group_file(tmp_path))}
    assert not composition.telegram_group_test(env, config).ok  # no group yet
    bot = Routed({"getUpdates": [ok([])]})
    assert not composition.telegram_group_setup(env, config, httpx.MockTransport(bot)).ok
    env = {
        "TELEGRAM_CREDENTIALS_FILE": str(
            group_file(tmp_path, group_chat_id="-100", group_topics={"instagram": 3})
        )
    }
    bot = Routed({"sendMessage": [ok({"message_id": 1})]})
    result = composition.telegram_group_test(env, config, httpx.MockTransport(bot))
    assert result.ok and result.lines == ["[ok]   sample card sent to Instagram"]
    [card] = bot.called("sendMessage")
    assert card["message_thread_id"] == 3 and "Sample card" in str(card["text"])
    down = Routed({"sendMessage": [httpx.Response(500, json={"ok": False})]})
    assert not composition.telegram_group_test(env, config, httpx.MockTransport(down)).ok
