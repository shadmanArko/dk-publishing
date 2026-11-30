"""The Dagster shell around the use cases, run in-process against real Postgres."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from dagster import (
    DagsterInstance,
    Definitions,
    EnvVar,
    ExecuteInProcessResult,
    Failure,
    RunRequest,
    SkipReason,
    build_run_status_sensor_context,
    build_sensor_context,
    job,
    op,
)

from dk_publishing import composition
from dk_publishing.adapters.config.platforms import ConfigError
from dk_publishing.application.services import Services
from dk_publishing.application.use_cases.approve import approve
from dk_publishing.application.use_cases.prepare import prepare_variant
from dk_publishing.application.use_cases.publish import publish_variant
from dk_publishing.domain import errors
from dk_publishing.entrypoints.dagster_defs import build_definitions, defs
from dk_publishing.entrypoints.dagster_defs.resources import NotifyResource, ServicesResource
from tests.integration.conftest import Seed
from tests.integration.rig import CONTENT, ME, SLOT, R, Rig, S
from tests.support import MIN, SimulatedCrash
from tests.support.fake_telegram import FakeNotifier

REPO = Path(__file__).resolve().parents[2]
_SERVICES: dict[str, Services] = {}


class FakeServicesResource(ServicesResource):
    """Same resource, but the use cases get the rig's fake clock and scripted publisher."""

    def services(self) -> Services:
        return _SERVICES[self.database_url]


def wire(rig: Rig) -> tuple[Definitions, ServicesResource]:
    _SERVICES[rig.conninfo] = rig.services
    resource = FakeServicesResource(database_url=rig.conninfo)
    return build_definitions(resource), resource


def evaluate(definitions: Definitions, resource: ServicesResource) -> list[Any]:
    sensor = definitions.get_sensor_def("due_actions")
    return list(sensor(build_sensor_context(resources={"services": resource})))  # type: ignore[arg-type]


def requests(definitions: Definitions, resource: ServicesResource) -> list[RunRequest]:
    return [r for r in evaluate(definitions, resource) if isinstance(r, RunRequest)]


def run(definitions: Definitions, request: RunRequest) -> ExecuteInProcessResult:
    assert request.job_name is not None
    job = definitions.get_job_def(request.job_name)
    return job.execute_in_process(
        run_config=request.run_config, instance=DagsterInstance.ephemeral()
    )


def test_every_expected_definition_is_present() -> None:
    names = {j.name for j in defs.jobs or []}
    assert names == {
        "prepare_variant",
        "publish_variant",
        "reconcile_variant",
        "schedule_native",
        "expire_variant",
        "housekeeping",
        "sync_sheet",
        "daily_digest",
        "renew_tokens",
        "token_health",
        "purge_media",
        "send_webhooks",
    }
    assert defs.get_sensor_def("due_actions").minimum_interval_seconds == 30
    assert defs.get_sensor_def("sheet_changed").minimum_interval_seconds == 120
    assert defs.get_sensor_def("notifications").minimum_interval_seconds == 60
    assert defs.get_sensor_def("failed_run_alert") is not None
    assert defs.get_sensor_def("webhook_delivery").minimum_interval_seconds == 30
    assert defs.get_sensor_def("group_buttons").minimum_interval_seconds == 10
    renewal = defs.get_schedule_def("token_renewal")
    assert (renewal.cron_schedule, renewal.execution_timezone) == ("30 3 * * *", "Europe/Berlin")
    digest = defs.get_schedule_def("daily_digest")
    assert (digest.cron_schedule, digest.execution_timezone) == ("0 8 * * *", "Europe/Berlin")
    cleanup = defs.get_schedule_def("media_cleanup")
    assert (cleanup.cron_schedule, cleanup.execution_timezone) == ("15 4 * * *", "Europe/Berlin")
    schedule = defs.get_schedule_def("housekeeping")
    assert (schedule.cron_schedule, schedule.execution_timezone) == ("*/5 * * * *", "Europe/Berlin")


def test_nothing_due_is_a_skip(conninfo: str, seed: Seed) -> None:
    definitions, resource = wire(Rig(conninfo, seed))
    [result] = evaluate(definitions, resource)
    assert isinstance(result, SkipReason)


def test_the_sensor_launches_one_keyed_run_per_due_action(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed)
    variant = rig.approved()
    definitions, resource = wire(rig)

    assert isinstance(evaluate(definitions, resource)[0], SkipReason)  # prepare is not due yet
    rig.clock.set(SLOT - 30 * MIN)
    [request] = requests(definitions, resource)

    assert request.run_key == f"prepare:{variant.id}:{variant.version}"
    assert request.job_name == "prepare_variant"
    assert request.tags["dk/variant"] == variant.id
    assert request.tags["dk/platform"] == "p" and request.tags["dk/account"]
    # Evaluating again yields the same key, which is what lets the daemon launch it only once.
    assert requests(definitions, resource)[0].run_key == request.run_key


def test_a_run_executes_the_use_case(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed)
    variant = rig.approved()
    definitions, resource = wire(rig)
    rig.clock.set(SLOT - 30 * MIN)

    [request] = requests(definitions, resource)
    assert run(definitions, request).success
    assert rig.get(variant.id).status is S.PREPARED

    rig.clock.set(SLOT)
    [request] = requests(definitions, resource)
    assert request.job_name == "publish_variant"
    assert run(definitions, request).success
    assert rig.get(variant.id).status is S.PUBLISHED and rig.posts(variant.id) == 1


def test_a_stale_run_is_a_success_that_does_nothing(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed)
    variant = rig.approved()
    definitions, resource = wire(rig)
    rig.clock.set(SLOT - 30 * MIN)
    [request] = requests(definitions, resource)
    assert prepare_variant(rig.services, variant.id, variant.version) is R.PREPARED  # someone else

    assert run(definitions, request).success
    assert rig.get(variant.id).version == variant.version + 2  # approved -> preparing -> prepared


def test_housekeeping_recovers_runs_that_died(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed, publish=[("after", SimulatedCrash())])
    variant = rig.prepared()
    rig.clock.set(SLOT)
    with pytest.raises(SimulatedCrash):
        publish_variant(rig.services, variant.id, variant.version)
    definitions, _ = wire(rig)

    rig.clock.advance(11 * MIN)
    assert (
        definitions.get_job_def("housekeeping")
        .execute_in_process(instance=DagsterInstance.ephemeral())
        .success
    )
    assert rig.get(variant.id).status is S.UNKNOWN

    [request] = requests(definitions, FakeServicesResource(database_url=rig.conninfo))
    assert request.job_name == "reconcile_variant"
    assert run(definitions, request).success
    assert rig.get(variant.id).status is S.PUBLISHED and rig.posts(variant.id) == 1


def test_a_day_of_posts_through_the_sensor_and_jobs(conninfo: str, seed: Seed) -> None:
    """The daemon, simulated: tick the sensor, launch each new run key once, advance the clock."""
    rig = Rig(conninfo, seed)
    definitions, resource = wire(rig)
    slots = [rig.clock.now() + timedelta(minutes=m) for m in (40, 70, 70, 95, 200)]
    ids = []
    for slot in slots:
        variant = rig.draft(publish_at=slot)
        assert approve(rig.services, variant.id, CONTENT, ME)[0] is R.APPROVED
        ids.append(variant.id)

    launched: set[str] = set()
    end = rig.clock.now() + timedelta(hours=6)
    while rig.clock.now() < end:
        for request in requests(definitions, resource):
            assert request.run_key is not None
            if request.run_key not in launched:
                launched.add(request.run_key)
                assert run(definitions, request).success
        rig.clock.advance(timedelta(seconds=30))

    for variant_id, slot in zip(ids, slots, strict=True):
        status, *_, published_at = rig.row(variant_id)
        assert status == "published" and rig.posts(variant_id) == 1
        assert timedelta(0) <= published_at - slot <= timedelta(minutes=1)  # type: ignore[operator]
    assert len(launched) == 2 * len(slots)  # one prepare and one publish each


def test_the_queue_allows_one_run_per_account_and_one_sync_at_a_time() -> None:
    for name in ("dagster.dev.yaml", "dagster.prod.yaml"):
        config = yaml.safe_load((REPO / "dagster" / name).read_text())
        limits = {
            x["key"]: x for x in config["run_coordinator"]["config"]["tag_concurrency_limits"]
        }
        assert limits["dk/account"]["limit"] == 1
        assert limits["dk/account"]["value"]["applyLimitPerUniqueValue"] is True
        assert limits["dk/sync"]["limit"] == 1
    prod = yaml.safe_load((REPO / "dagster" / "dagster.prod.yaml").read_text())
    assert prod["storage"]["postgres"]["postgres_url"] == {"env": "DAGSTER_DATABASE_URL"}


def test_build_services_wires_only_platforms_that_are_on(conninfo: str, dry_config: Path) -> None:
    services = composition.build_services(conninfo, dry_config)
    assert services.publishers.for_platform("instagram").capabilities.native_window is None
    # Facebook keeps its native window; each row's `delivery` decides whether the planner uses it.
    assert services.publishers.for_platform("facebook").capabilities.native_window == (
        timedelta(minutes=10),
        timedelta(days=30),
    )
    from dk_publishing.adapters.platforms.registry import UnknownPlatform

    off = dry_config.parent / "platforms-off.yaml"
    off.write_text(
        dry_config.read_text().replace(
            "reddit:    {tab: Reddit, mode: dry_run}", "reddit:    {tab: Reddit, mode: off}"
        )
    )
    with pytest.raises(UnknownPlatform):
        composition.build_services(conninfo, off).publishers.for_platform("reddit")  # mode: off


def test_a_platform_without_an_adapter_stops_start_up(tmp_path: Path, conninfo: str) -> None:
    config = tmp_path / "platforms.yaml"
    config.write_text("platforms:\n  linkedin: {mode: live}\n")
    with pytest.raises(ConfigError, match="no such adapter is built yet"):
        composition.build_services(conninfo, config)


def test_the_database_url_comes_from_the_environment(
    conninfo: str, monkeypatch: pytest.MonkeyPatch, seed: Seed, dry_config: Path
) -> None:
    """The real, unfaked resource builds working services from DATABASE_URL."""
    monkeypatch.setenv("DATABASE_URL", conninfo)
    post_id, account_id = seed.post_and_account("DK-ENV")
    with psycopg.connect(conninfo) as conn:
        conn.execute(
            """INSERT INTO publishing.variants (tenant_id, post_id, platform, account_id, publish_at)
               VALUES ('dk', %s::uuid, 'instagram', %s::uuid, now())""",
            (post_id, account_id),
        )
    unfaked = build_definitions(
        ServicesResource(database_url=EnvVar("DATABASE_URL"), platforms_config=str(dry_config))
    )
    resolved = unfaked.get_job_def("housekeeping").execute_in_process(
        instance=DagsterInstance.ephemeral()
    )
    assert resolved.success


def test_rehearsal_seeding_uses_dry_run_platforms_only_never_the_live_one(conninfo: str) -> None:
    results = composition.seed_rehearsal(
        conninfo, count=2, spacing=timedelta(minutes=5), platforms=None
    )
    assert results == [R.APPROVED] * 16  # 2 posts x the 8 dry-run platforms
    with psycopg.connect(conninfo) as conn:
        platforms = {
            r[0] for r in conn.execute("SELECT DISTINCT platform FROM publishing.variants")
        }
    assert len(platforms) == 8 and "facebook" not in platforms


def test_a_rehearsal_cannot_be_pointed_at_a_live_platform(conninfo: str) -> None:
    with pytest.raises(ConfigError, match="facebook: not a dry-run platform"):
        composition.seed_rehearsal(
            conninfo, count=1, spacing=timedelta(minutes=5), platforms=["facebook"]
        )
    with psycopg.connect(conninfo) as conn:
        assert conn.execute("SELECT count(*) FROM publishing.variants").fetchone() == (0,)


def test_a_native_post_is_handed_over_by_its_own_job_and_published_by_the_platform(
    conninfo: str, seed: Seed
) -> None:
    from dk_publishing.application.use_cases.approve import approve
    from tests.support import NATIVE_CAPS

    rig = Rig(conninfo, seed, caps=NATIVE_CAPS)
    definitions, resource = wire(rig)
    variant = rig.draft()
    approve(rig.services, variant.id, {"caption": "Eid", "delivery": "native"}, ME)

    [request] = requests(definitions, resource)
    assert request.job_name == "schedule_native"
    assert request.run_key == f"schedule_native:{variant.id}:{rig.get(variant.id).version}"
    assert run(definitions, request).success
    assert rig.get(variant.id).status is S.SCHEDULED_NATIVE

    rig.clock.set(SLOT + 10 * MIN)  # the platform has published it; the next look confirms it
    [verify] = requests(definitions, resource)
    assert verify.job_name == "reconcile_variant" and run(definitions, verify).success
    assert rig.get(variant.id).status is S.PUBLISHED and rig.publisher.calls["publish"] == 0


# --- alerts -------------------------------------------------------------------------------------


class FakeNotify(NotifyResource):
    """Same resource, but Telegram is a recorder, the clock is the rig's and the heartbeat counts."""

    def services(self) -> Services:
        return _SERVICES[self.database_url]

    def notifier(self) -> FakeNotifier | None:
        return _TELEGRAM.get(self.database_url)

    def warnings(self) -> list[str]:
        return ["a token is running out"]

    def health_failures(self) -> list[str]:
        return []

    def heartbeat(self) -> bool | None:
        _BEATS.append(self.database_url)
        return True


_TELEGRAM: dict[str, FakeNotifier] = {}
_BEATS: list[str] = []


def alert_wiring(
    rig: Rig, *, telegram: bool = True
) -> tuple[Definitions, FakeNotify, FakeNotifier]:
    definitions, _ = wire(rig)
    notify = FakeNotify(database_url=rig.conninfo)
    recorder = FakeNotifier()
    if telegram:
        _TELEGRAM[rig.conninfo] = recorder
    return definitions, notify, recorder


def test_the_notification_sensor_sends_failures_and_pings_the_heartbeat(
    conninfo: str, seed: Seed
) -> None:
    rig = Rig(conninfo, seed, publish=[errors.Rejected("no good")])
    variant = rig.prepared()
    rig.clock.set(SLOT)
    assert publish_variant(rig.services, variant.id, variant.version) is R.FAILED
    definitions, notify, telegram = alert_wiring(rig)

    sensor = definitions.get_sensor_def("notifications")
    result = list(sensor(build_sensor_context(resources={"notify": notify})))  # type: ignore[arg-type]
    assert isinstance(result[0], SkipReason) and "sent 1 alert" in str(result[0].skip_message)
    assert "no good" in telegram.sent[0] and _BEATS[-1] == conninfo


def test_without_telegram_the_sensor_skips_quietly_but_still_pings(
    conninfo: str, seed: Seed
) -> None:
    rig = Rig(conninfo, seed)
    definitions, notify, _ = alert_wiring(rig, telegram=False)
    before = len(_BEATS)
    result = list(
        definitions.get_sensor_def("notifications")(
            build_sensor_context(resources={"notify": notify})  # type: ignore[arg-type]
        )
    )
    assert "not configured" in str(result[0].skip_message) and len(_BEATS) == before + 1


def test_the_digest_job_sends_the_morning_message_once(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed)
    definitions, notify, telegram = alert_wiring(rig)
    job = definitions.get_job_def("daily_digest")
    resources = {"notify": notify}
    for _ in range(2):
        assert job.execute_in_process(
            instance=DagsterInstance.ephemeral(), resources=resources
        ).success
    assert len(telegram.sent) == 1 and "a token is running out" in telegram.sent[0]


def test_a_failed_run_alerts_once_and_never_crashes_the_sensor(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed)
    definitions, notify, telegram = alert_wiring(rig)

    @op
    def boom() -> None:
        raise Failure("the sync was halted: 9 cancellations")

    @job
    def exploding() -> None:
        boom()

    instance = DagsterInstance.ephemeral()
    failed = exploding.execute_in_process(instance=instance, raise_on_error=False)
    assert not failed.success
    sensor = definitions.get_sensor_def("failed_run_alert")
    context = build_run_status_sensor_context(
        sensor_name="failed_run_alert",
        dagster_instance=instance,
        dagster_run=failed.dagster_run,
        dagster_event=failed.get_run_failure_event(),
        resources={"notify": notify},
    ).for_run_failure()
    sensor(context)
    sensor(context)
    assert len(telegram.sent) == 1 and "9 cancellations" in telegram.sent[0]
    assert "exploding" in telegram.sent[0]


class HalfConfiguredNotify(FakeNotify):
    def notifier(self) -> FakeNotifier | None:
        raise ConfigError("dk.json needs bot_token and chat_id")


def test_half_filled_telegram_settings_are_reported_not_raised(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed)
    definitions, _, _ = alert_wiring(rig)
    notify = HalfConfiguredNotify(database_url=rig.conninfo)

    sensor = definitions.get_sensor_def("notifications")
    result = list(sensor(build_sensor_context(resources={"notify": notify})))  # type: ignore[arg-type]
    assert "set up incompletely" in str(result[0].skip_message)

    digest = definitions.get_job_def("daily_digest").execute_in_process(
        instance=DagsterInstance.ephemeral(), resources={"notify": notify}
    )
    assert digest.success


class FailingLogins(FakeNotify):
    def health_failures(self) -> list[str]:
        return ["[FAIL] the token lacks permission: pages_manage_posts"]


def test_the_nightly_health_job_warns_once_and_stays_quiet_when_all_is_well(
    conninfo: str, seed: Seed
) -> None:
    rig = Rig(conninfo, seed)
    definitions, _, telegram = alert_wiring(rig)
    job_def = definitions.get_job_def("token_health")
    instance = DagsterInstance.ephemeral()

    quiet = FakeNotify(database_url=rig.conninfo)  # health_failures() of the fake: none
    quiet_run = job_def.execute_in_process(instance=instance, resources={"notify": quiet})
    assert quiet_run.success and telegram.sent == []

    broken = FailingLogins(database_url=rig.conninfo)
    for _ in range(2):
        assert job_def.execute_in_process(instance=instance, resources={"notify": broken}).success
    assert len(telegram.sent) == 1 and "pages_manage_posts" in telegram.sent[0]

    assert (
        defs.get_schedule_def("token_health").cron_schedule == "45 3 * * *"
    )  # after the 03:30 renewal


def test_the_health_job_survives_telegram_being_half_set_up(conninfo: str, seed: Seed) -> None:
    rig = Rig(conninfo, seed)
    definitions, _, _ = alert_wiring(rig)

    class HalfBroken(HalfConfiguredNotify):
        def health_failures(self) -> list[str]:
            return ["[FAIL] something"]

    result = definitions.get_job_def("token_health").execute_in_process(
        instance=DagsterInstance.ephemeral(),
        resources={"notify": HalfBroken(database_url=rig.conninfo)},
    )
    assert result.success


def test_a_brief_network_failure_in_the_sheet_sync_is_retried_not_reported() -> None:
    from dk_publishing.entrypoints.dagster_defs.jobs import SYNC_RETRY, sync_sheet_op

    assert sync_sheet_op.retry_policy is SYNC_RETRY
    assert SYNC_RETRY.max_retries == 3 and SYNC_RETRY.delay == 30
    # the deliberate stop (too many cancellations) is never retried
    from dk_publishing.entrypoints.dagster_defs import jobs

    source = Path(jobs.__file__).read_text()
    assert "allow_retries=False" in source


def test_a_run_killed_by_a_restart_is_failed_instead_of_blocking_the_queue() -> None:
    """A deploy in the middle of a sync once left a run 'starting' forever, which blocked every
    later sync through the one-sync-at-a-time limit. Run monitoring must stay on, in both files."""
    from pathlib import Path

    import yaml
    from dagster import DagsterInstance

    folder = Path(__file__).resolve().parents[2] / "dagster"
    for name in ("dagster.dev.yaml", "dagster.prod.yaml"):
        monitoring = yaml.safe_load((folder / name).read_text())["run_monitoring"]
        assert monitoring["enabled"] is True and monitoring["start_timeout_seconds"] <= 300
        assert monitoring["max_resume_run_attempts"] == 0, name  # fail it, never resume a sync
    dev = yaml.safe_load((folder / "dagster.dev.yaml").read_text())
    with DagsterInstance.local_temp(overrides=dev) as instance:  # the settings are valid
        assert instance.run_monitoring_enabled
        assert instance.run_monitoring_settings["start_timeout_seconds"] == 180
