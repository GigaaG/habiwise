import json
import sqlite3
import ssl
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion

from habiwise import knmi_edr, knmi_refresh, observation_archive_cli
from habiwise import knmi_notification_cli as cli
from habiwise import knmi_notifications as knmi
from habiwise.event_collection import ArchiveReceiver, ReceiptDeferred
from habiwise.knmi_refresh import EVENT_POLICY
from habiwise.observation_archive import ObservationArchive

NOW = datetime(2026, 12, 15, 11, 0, tzinfo=UTC)
CLIENT_ID = "e86cd308-e0f1-4489-a6b8-8a31c04f723a"
TEST_KEY = "fictional-notification-key"


def event(kind: str = "created", stamp: str = "202501022350") -> dict[str, object]:
    # Fictional fixture based on KNMI's shared FileEvent schema.
    return {
        "specversion": "1.0.0",
        "type": f"nl.knmi.dataplatform.file.{kind}.v1",
        "source": "https://dataplatform.knmi.nl",
        "id": "fictional-event-1",
        "time": "2025-01-03T00:03:00Z",
        "datacontenttype": "application/json",
        "data": {
            "datasetName": knmi.DATASET,
            "datasetVersion": "1.0",
            "filename": f"KMDS__OPER_P___10M_OBS_L2_{stamp}.nc",
            "url": "https://example.invalid/path?secret=hidden",
        },
    }


def payload(kind: str = "created", stamp: str = "202501022350") -> bytes:
    return json.dumps(event(kind, stamp)).encode()


@pytest.mark.parametrize(
    ("stamp", "start", "end"),
    [
        ("202501031310", "2025-01-03T13:00", "2025-01-03T13:10"),
        ("202501030000", "2025-01-02T23:50", "2025-01-03T00:00"),
        ("202502010000", "2025-01-31T23:50", "2025-02-01T00:00"),
        ("202701010000", "2026-12-31T23:50", "2027-01-01T00:00"),
        ("202402290000", "2024-02-28T23:50", "2024-02-29T00:00"),
        ("202403010000", "2024-02-29T23:50", "2024-03-01T00:00"),
        ("202612151450", "2026-12-15T14:40", "2026-12-15T14:50"),
        ("202612151500", "2026-12-15T14:50", "2026-12-15T15:00"),
    ],
)
def test_reporting_interval_ends_at_filename_timestamp(
    stamp: str, start: str, end: str
) -> None:
    notification = knmi.parse_notification(
        knmi.TOPICS[1],
        payload("updated", stamp),
        received_at=datetime.fromisoformat(end).replace(tzinfo=UTC),
    )
    assert notification.event_type == "updated"
    assert notification.interval_start == datetime.fromisoformat(start + "+00:00")
    assert notification.valid_at == datetime.fromisoformat(end + "+00:00")
    assert notification.event_time == datetime(2025, 1, 3, 0, 3, tzinfo=UTC)
    assert notification.event_id == "fictional-event-1"


def test_same_file_events_keep_distinct_identity_and_timestamps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received = datetime.fromisoformat("2026-12-15T15:04:10.821462+00:00")
    monkeypatch.setattr(knmi, "_utc_now", lambda: received)
    summaries = []
    for kind, topic in zip(("created", "updated"), knmi.TOPICS, strict=True):
        document = event(kind, "202612151500") | {
            "id": f"fictional-{kind}",
            "specversion": "1.0",
            "time": "2026-12-15T15:04:09Z",
        }
        summaries.append(
            knmi._summarize(
                Mock(
                    topic=topic,
                    payload=json.dumps(document).encode(),
                    qos=1,
                    dup=False,
                    retain=False,
                )
            )
        )
    created, updated = summaries
    assert created["event_type"] == "created"
    assert updated["event_type"] == "updated"
    assert created["event_fingerprint"] != updated["event_fingerprint"]
    for summary in summaries:
        assert summary["filename"] == "KMDS__OPER_P___10M_OBS_L2_202612151500.nc"
        assert summary["event_time"] == "2026-12-15T15:04:09+00:00"
        assert summary["received_at"] == received.isoformat()
        assert summary["valid_at"] == "2026-12-15T15:00:00+00:00"


@pytest.mark.parametrize(
    "stamp", ["202502291230", "202502032360", "202502031231", "000101010000", "extra"]
)
def test_invalid_filename_or_timestamp(stamp: str) -> None:
    with pytest.raises(knmi.NotificationError, match="filename"):
        knmi.parse_notification(knmi.TOPICS[0], payload(stamp=stamp))


@pytest.mark.parametrize(
    ("topic", "raw", "reason"),
    [
        ("unexpected", b"{}", "topic"),
        (
            "dataplatform/file/v1/10-minute-in-situ-meteorological-observations/2.0/created",
            b"{}",
            "topic",
        ),
        (None, b"\xff", "JSON"),
        (None, b'{"a":0,"a":1}', "JSON"),
        (None, b"[]", "object"),
        (None, b"x" * 8193, "size"),
    ],
)
def test_rejects_unexpected_and_oversized_input(
    topic: str | None, raw: bytes, reason: str
) -> None:
    with pytest.raises(knmi.NotificationError, match=reason):
        knmi.parse_notification(topic or knmi.TOPICS[0], raw)


@pytest.mark.parametrize(
    ("updated", "reason"),
    [
        ({"time": "2025-01-03T00:03:00"}, "timestamp"),
        ({"time": "2025-01-03T00:03:00+01:00"}, "timestamp"),
        ({"time": "2025-01-03T00:03:00+00:60"}, "timestamp"),
        ({"time": "2025-01-03T25:03:00Z"}, "timestamp"),
        ({"time": None}, "timestamp"),
        ({"type": "nl.knmi.dataplatform.file.updated.v1"}, "event type"),
        ({"specversion": "99.0"}, "specversion"),
        ({"id": ""}, "identity"),
        ({"data": {"datasetName": knmi.DATASET, "datasetVersion": "2.0"}}, "dataset"),
    ],
)
def test_invalid_envelope(updated: dict[str, object], reason: str) -> None:
    with pytest.raises(knmi.NotificationError, match=reason):
        knmi.parse_notification(knmi.TOPICS[0], json.dumps(event() | updated).encode())


def test_missing_event_time_stays_unknown() -> None:
    data = event()
    del data["time"]
    data["specversion"] = "1.0"
    notification = knmi.parse_notification(knmi.TOPICS[0], json.dumps(data).encode())
    assert notification.event_time is None
    assert notification.valid_at == datetime(2025, 1, 2, 23, 50, tzinfo=UTC)


@pytest.mark.parametrize("seconds, messages", [(0, 3), (1801, 3), (30, 0), (30, 101)])
def test_invalid_session_limits(seconds: int, messages: int) -> None:
    with pytest.raises(knmi.NotificationError, match="Choose"):
        knmi.SessionLimits(seconds, messages)


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, Mock]:
    client = Mock(spec=mqtt.Client)
    client.connect.return_value = mqtt.MQTT_ERR_SUCCESS
    client.loop.return_value = mqtt.MQTT_ERR_SUCCESS
    client.subscribe.return_value = (mqtt.MQTT_ERR_SUCCESS, 12)
    factory = Mock(return_value=client)
    monkeypatch.setattr(mqtt, "Client", factory)
    monkeypatch.setattr(knmi, "_utc_now", lambda: NOW)
    return client, factory


def connack(client: Mock, reason: int = 0) -> None:
    client.on_connect(client, None, mqtt.ConnectFlags(False), Mock(value=reason), None)


def suback(client: Mock, *reasons: int) -> None:
    client.on_subscribe(client, None, 12, [Mock(value=code) for code in reasons], None)


def publish(client: Mock, raw: bytes, *, duplicate: bool = False) -> None:
    client.on_message(
        client,
        None,
        Mock(topic=knmi.TOPICS[0], payload=raw, qos=1, dup=duplicate, retain=False),
    )


def test_live_session_is_bounded_and_reports_duplicate_deliveries(
    transport: tuple[Mock, Mock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, factory = transport
    edr = Mock(side_effect=AssertionError("The diagnostic must not use EDR."))
    monkeypatch.setattr(knmi_edr, "fetch_observations", edr)
    monkeypatch.setattr(knmi_edr, "fetch_history", edr)

    def burst() -> int:
        publish(client, payload())
        publish(client, b"invalid")
        publish(client, payload(), duplicate=True)
        publish(client, payload())
        return mqtt.MQTT_ERR_SUCCESS

    steps: list[Callable[[], int | None]] = [
        lambda: connack(client),
        lambda: suback(client, 1, 1),
        burst,
    ]

    def tick(timeout: float) -> int:
        assert 0 < timeout <= 1
        return steps[client.loop.call_count - 1]() or mqtt.MQTT_ERR_SUCCESS

    client.loop.side_effect = tick
    output: list[dict[str, object]] = []
    knmi.receive(knmi.SessionLimits(30, 3), CLIENT_ID, TEST_KEY, output.append)
    assert [line["status"] for line in output] == [
        "connected",
        "subscribed",
        "notification",
        "rejected",
        "notification",
        "message_limit",
    ]
    assert output[2]["event_fingerprint"] == output[4]["event_fingerprint"]
    assert output[4]["duplicate"] is True
    assert output[2]["received_at"] == NOW.isoformat()
    assert "secret" not in repr(output)
    assert "fictional-event-1" not in repr(output)
    factory.assert_called_once_with(
        CallbackAPIVersion.VERSION2,
        client_id=CLIENT_ID,
        protocol=mqtt.MQTTv5,
        transport="websockets",
        reconnect_on_failure=False,
    )
    context = client.tls_set_context.call_args.args[0]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert client.ws_set_options.call_args.kwargs["path"] == "/mqtt"
    client.username_pw_set.assert_called_once_with("token", TEST_KEY)
    assert client.connect.call_args.args == ("mqtt.dataplatform.knmi.nl", 443)
    assert client.connect.call_args.kwargs["clean_start"] is True
    properties = client.connect.call_args.kwargs["properties"]
    assert properties.SessionExpiryInterval == 0
    assert properties.ReceiveMaximum == 1
    assert properties.MaximumPacketSize >= 8192
    client.subscribe.assert_called_once_with([(topic, 1) for topic in knmi.TOPICS])
    client.disconnect.assert_called_once()
    edr.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("auth", "authentication"),
        ("connect", "connection"),
        ("subscribe", "subscription"),
        ("socket", "transport"),
        ("connect_timeout", "connection timed out"),
        ("subscribe_timeout", "subscription timed out"),
        ("idle", None),
        ("interrupted", None),
    ],
)
def test_session_termination(
    transport: tuple[Mock, Mock],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    message: str | None,
) -> None:
    client, _ = transport
    seconds = 0.0
    monkeypatch.setattr(knmi, "monotonic", lambda: seconds)

    def tick(timeout: float) -> int:
        nonlocal seconds
        seconds += timeout
        if failure == "interrupted":
            raise KeyboardInterrupt
        if failure == "socket":
            raise OSError(TEST_KEY)
        if failure == "auth":
            connack(client, 135)
        elif failure == "connect":
            connack(client, 136)
        elif failure != "connect_timeout" and client.loop.call_count == 1:
            connack(client)
        elif failure == "subscribe":
            suback(client, 1, 135)
        elif failure == "idle" and client.loop.call_count == 2:
            suback(client, 1, 1)
        return mqtt.MQTT_ERR_SUCCESS

    client.loop.side_effect = tick
    output: list[dict[str, object]] = []
    if message:
        with pytest.raises(knmi.NotificationError, match=message) as error:
            knmi.receive(knmi.SessionLimits(30, 3), CLIENT_ID, TEST_KEY, output.append)
        assert TEST_KEY not in str(error.value)
    else:
        knmi.receive(knmi.SessionLimits(30, 3), CLIENT_ID, TEST_KEY, output.append)
        assert output[-1]["status"] == (
            "interrupted" if failure == "interrupted" else "timed_out"
        )
    client.disconnect.assert_called_once()


def test_cli_preview_has_no_side_effects(
    transport: tuple[Mock, Mock], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["topics"] == list(knmi.TOPICS)
    assert preview["status"] == "preview"
    transport[1].assert_not_called()


@pytest.mark.parametrize("key", [None, "", "secret with spaces", "secret\n"])
def test_live_requires_usable_notification_key(
    transport: tuple[Mock, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    key: str | None,
) -> None:
    monkeypatch.setenv("HABIWISE_KNMI_EDR_API_KEY", TEST_KEY)
    if key is None:
        monkeypatch.delenv(knmi.API_KEY_ENV, raising=False)
    else:
        monkeypatch.setenv(knmi.API_KEY_ENV, key)
    assert cli.main(["--live", "--client-id", CLIENT_ID]) == 1
    error = capsys.readouterr().err
    assert knmi.API_KEY_ENV in error and "secret" not in error
    transport[1].assert_not_called()


@pytest.mark.parametrize("client_id", ["", "invalid-private-id"])
def test_live_requires_uuid_before_creating_transport(
    transport: tuple[Mock, Mock], client_id: str
) -> None:
    with pytest.raises(knmi.NotificationError, match="UUID4") as error:
        knmi.receive(knmi.SessionLimits(), client_id, TEST_KEY, Mock())
    assert "private" not in str(error.value)
    transport[1].assert_not_called()


# Durable production session


@pytest.fixture
def durable(
    transport: tuple[Mock, Mock], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Mock, ObservationArchive, list[str]]:
    client, _ = transport
    archive = ObservationArchive(tmp_path / "receipt.sqlite3")
    archive.initialize()
    monkeypatch.setattr(knmi, "_utc_now", lambda: NOW.replace(hour=15, minute=3))
    log: list[str] = []

    def ack(mid: int, qos: int) -> int:
        summary = archive.collection_summary(knmi.SOURCE, NOW, EVENT_POLICY)
        log.append(f"ack {mid} after {summary.events} events")
        return mqtt.MQTT_ERR_SUCCESS

    client.ack.side_effect = ack
    edr = Mock(side_effect=AssertionError("Receipt must not use EDR."))
    monkeypatch.setattr(knmi_edr, "fetch_observations", edr)
    monkeypatch.setattr(knmi_edr, "fetch_ticks", edr)
    monkeypatch.setattr(knmi_edr, "fetch_history", edr)
    return client, archive, log


def deliver(
    client: Mock, raw: bytes, mid: int, topic: str = knmi.TOPICS[0], *, qos: int = 1
) -> None:
    client.on_message(
        client,
        None,
        Mock(topic=topic, payload=raw, qos=qos, dup=False, retain=False, mid=mid),
    )


def receiver(archive: ObservationArchive) -> ArchiveReceiver:
    return ArchiveReceiver(
        archive,
        knmi.SOURCE,
        knmi_refresh.scopes(["0-20000-0-06249"], ["ta", "ff"]),
        EVENT_POLICY,
        clock=lambda: NOW,
    )


def run_steps(client: Mock, steps: list[Callable[[], object]]) -> None:
    def tick(timeout: float) -> int:
        index = client.loop.call_count - 1
        if index < len(steps):
            steps[index]()
        return mqtt.MQTT_ERR_SUCCESS

    client.loop.side_effect = tick


def test_durable_session_acknowledges_only_after_commit(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    client, archive, log = durable
    updated = json.dumps(event("updated", "202612151500") | {"id": "u"}).encode()
    run_steps(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, 1, 1),
            lambda: deliver(client, payload("created", "202612151500"), 7),
            lambda: deliver(client, payload("created", "202612151500"), 8),
            lambda: deliver(client, updated, 9, knmi.TOPICS[1]),
        ],
    )
    output: list[dict[str, object]] = []
    knmi.collect(
        knmi.SessionLimits(30, 3), CLIENT_ID, TEST_KEY, receiver(archive), output.append
    )
    assert [line["status"] for line in output] == [
        "connected",
        "subscribed",
        "new",
        "duplicate",
        "new",
        "message_limit",
    ]
    assert output[0]["session_present"] is False and output[1]["durable"] is True
    assert (output[2]["new_work"], output[4]["merged_work"]) == (1, 1)
    assert log == [
        "ack 7 after 1 events",
        "ack 8 after 1 events",
        "ack 9 after 2 events",
    ]
    client.manual_ack_set.assert_called_once_with(True)
    assert client.connect.call_args.kwargs["clean_start"] is False
    properties = client.connect.call_args.kwargs["properties"]
    assert properties.SessionExpiryInterval == 86_400
    assert properties.ReceiveMaximum == 1
    client.subscribe.assert_called_once_with([(topic, 1) for topic in knmi.TOPICS])
    assert "fictional-event-1" not in repr(output) and "secret" not in repr(output)
    assert archive.notification_session(knmi.SOURCE, NOW)[1] is True


def test_resumed_session_skips_subscription_and_keeps_queued_delivery(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    client, archive, log = durable
    archive.notification_session(knmi.SOURCE, NOW)
    archive.record_subscription(knmi.SOURCE, NOW)

    def resume() -> None:
        client.on_connect(client, None, mqtt.ConnectFlags(True), Mock(value=0), None)
        deliver(client, payload(), 3)

    run_steps(client, [resume])
    output: list[dict[str, object]] = []
    knmi.collect(
        knmi.SessionLimits(30, 1), CLIENT_ID, TEST_KEY, receiver(archive), output.append
    )
    assert [line["status"] for line in output] == [
        "connected",
        "resumed",
        "new",
        "message_limit",
    ]
    client.subscribe.assert_not_called()
    assert log == ["ack 3 after 1 events"]


def test_lost_broker_session_subscribes_again(
    durable: tuple[Mock, ObservationArchive, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, archive, _ = durable
    archive.notification_session(knmi.SOURCE, NOW)
    archive.record_subscription(knmi.SOURCE, NOW)
    run_steps(client, [lambda: connack(client), lambda: suback(client, 1, 0)])
    output: list[dict[str, object]] = []
    seconds = 0.0
    monkeypatch.setattr(knmi, "monotonic", lambda: seconds)
    original = client.loop.side_effect

    def tick(timeout: float) -> int:
        nonlocal seconds
        seconds += timeout
        return int(original(timeout))

    client.loop.side_effect = tick
    knmi.collect(
        knmi.SessionLimits(3, 1), CLIENT_ID, TEST_KEY, receiver(archive), output.append
    )
    assert output[1] == {
        "status": "subscribed",
        "granted_qos": dict(zip(knmi.TOPICS, (1, 0), strict=True)),
        "durable": False,
    }
    assert output[-1]["status"] == "timed_out"


@pytest.mark.parametrize("failure", ["persist", "reject", "ack"])
def test_local_failure_stops_without_acknowledging(
    durable: tuple[Mock, ObservationArchive, list[str]], failure: str
) -> None:
    client, archive, log = durable
    with closing(sqlite3.connect(archive.path)) as db, db:
        target = (
            "ON notification_events"
            if failure != "reject"
            else "OF rejected ON notification_sessions"
        )
        db.execute(
            f"""CREATE TRIGGER reject_write BEFORE UPDATE {target}
                BEGIN SELECT RAISE(ABORT, 'private disk failure'); END"""
        )
        if failure == "persist":
            db.execute(
                """CREATE TRIGGER reject_insert BEFORE INSERT ON notification_events
                   BEGIN SELECT RAISE(ABORT, 'private disk failure'); END"""
            )
    if failure == "ack":
        client.ack.side_effect = lambda mid, qos: mqtt.MQTT_ERR_NO_CONN
    raw = b"invalid" if failure == "reject" else payload()
    run_steps(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, 1, 1),
            lambda: deliver(client, raw, 5),
        ],
    )
    output: list[dict[str, object]] = []
    with pytest.raises(knmi.NotificationError) as error:
        knmi.collect(
            knmi.SessionLimits(30, 3),
            CLIENT_ID,
            TEST_KEY,
            receiver(archive),
            output.append,
        )
    assert "private" not in str(error.value)
    client.disconnect.assert_called_once()
    summary = archive.collection_summary(knmi.SOURCE, NOW, EVENT_POLICY)
    if failure == "ack":
        assert "acknowledgement" in str(error.value) and summary.events == 1
    else:
        assert isinstance(error.value, knmi.ReceiptError)
        assert "not acknowledged" in str(error.value)
        assert log == [] and summary.events == 0


def test_a_clock_step_before_persistence_stops_without_acknowledging(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    """The refusal is not a receipt error: it ends the session and withholds PUBACK."""
    from _time_support import Clocks

    from habiwise.time_integrity import ClockRefused, SyncEvidence, active

    client, archive, log = durable
    clocks = Clocks()
    clocks.sync = SyncEvidence.SYNCHRONIZED
    guard = clocks.guard()

    def step_then_deliver() -> None:
        clocks.step(timedelta(days=30))  # between the broker's message and its commit
        deliver(client, payload(), 5)

    run_steps(
        client,
        [lambda: connack(client), lambda: suback(client, 1, 1), step_then_deliver],
    )
    with active(guard), pytest.raises(ClockRefused) as refusal:
        knmi.collect(
            knmi.SessionLimits(30, 3),
            CLIENT_ID,
            TEST_KEY,
            receiver(archive),
            lambda record: None,
        )
    assert refusal.value.boundary == "record_event"
    assert "Nothing was changed" not in str(refusal.value)
    client.disconnect.assert_called_once()
    assert log == [], "no PUBACK for an event that was not stored"
    assert archive.collection_summary(knmi.SOURCE, NOW, EVENT_POLICY).events == 0


def test_malformed_delivery_is_counted_and_acknowledged(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    client, archive, log = durable
    run_steps(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, 1, 1),
            lambda: deliver(client, b'{"a":1}', 4),
        ],
    )
    output: list[dict[str, object]] = []
    knmi.collect(
        knmi.SessionLimits(30, 1), CLIENT_ID, TEST_KEY, receiver(archive), output.append
    )
    assert output[2]["status"] == "rejected" and "a" not in output[2]
    assert log == ["ack 4 after 0 events"]
    summary = archive.collection_summary(knmi.SOURCE, NOW, EVENT_POLICY)
    assert summary.session is not None and summary.session.rejected == 1


@pytest.mark.parametrize("stamp", ["201112312350", "999912312350"])
def test_implausible_validity_is_rejected_without_admitting_work(
    durable: tuple[Mock, ObservationArchive, list[str]], stamp: str
) -> None:
    client, archive, log = durable
    run_steps(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, 1, 1),
            lambda: deliver(client, payload(stamp=stamp), 7),
        ],
    )
    output: list[dict[str, object]] = []
    knmi.collect(
        knmi.SessionLimits(30, 1), CLIENT_ID, TEST_KEY, receiver(archive), output.append
    )
    assert output[2]["status"] == "rejected"
    assert (
        output[2]["reason"]
        == "Notification validity is outside the KNMI collection window."
    )
    assert log == ["ack 7 after 0 events"]
    assert archive.pending_work(1) == []


def test_recent_clock_skew_and_delayed_correction_are_accepted() -> None:
    for valid in (NOW + timedelta(minutes=10), NOW - timedelta(days=8)):
        parsed = knmi.parse_notification(
            knmi.TOPICS[1],
            payload("updated", valid.strftime("%Y%m%d%H%M")),
            received_at=NOW,
        )
        assert parsed.valid_at == valid


@pytest.mark.parametrize("reason", ["busy", "events", "pending-work"])
def test_receiver_reports_safe_backpressure_without_puback(
    durable: tuple[Mock, ObservationArchive, list[str]],
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, archive, log = durable
    sink = receiver(archive)
    if reason == "busy":
        monkeypatch.setattr(
            archive, "record_event", Mock(side_effect=ReceiptDeferred("busy"))
        )
    else:
        sink.policy = replace(
            EVENT_POLICY,
            max_pending_work=1,
            max_retained_events=0,
            event_admission_limit=1
            if reason == "events"
            else EVENT_POLICY.event_admission_limit,
        )
        initial = knmi.parse_notification(knmi.TOPICS[0], payload(), received_at=NOW)
        sink.persist(knmi.provider_event(initial), NOW)
    run_steps(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, 1, 1),
            lambda: deliver(
                client, payload(stamp="202612151500").replace(b"event-1", b"event-2"), 7
            ),
        ],
    )
    with pytest.raises(knmi.ReceiptError) as caught:
        knmi.collect(
            knmi.SessionLimits(30, 1), CLIENT_ID, TEST_KEY, sink, lambda record: None
        )
    assert ReceiptDeferred(reason).diagnostic in str(caught.value)
    assert "No PUBACK" in str(caught.value)
    client.ack.assert_not_called()
    assert not log


def test_message_limit_leaves_later_deliveries_unacknowledged(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    client, archive, log = durable

    def burst() -> None:
        deliver(client, payload(stamp="202612151450"), 1)
        deliver(
            client, payload(stamp="202612151500").replace(b"event-1", b"event-2"), 2
        )

    run_steps(client, [lambda: connack(client), lambda: suback(client, 1, 1), burst])
    output: list[dict[str, object]] = []
    knmi.collect(
        knmi.SessionLimits(30, 1), CLIENT_ID, TEST_KEY, receiver(archive), output.append
    )
    assert output[-1] == {"status": "message_limit", "received": 1}
    assert log == ["ack 1 after 1 events"]


@pytest.mark.parametrize("qos", [0, 1])
def test_cli_live_receive_uses_the_archive_client_id_and_requests_nothing(
    durable: tuple[Mock, ObservationArchive, list[str]],
    transport: tuple[Mock, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    qos: int,
) -> None:
    client, archive, log = durable
    monkeypatch.setenv(knmi.API_KEY_ENV, TEST_KEY)
    run_steps(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, qos, qos),
            lambda: deliver(client, payload("created", "202612151500"), 2, qos=qos),
        ],
    )
    command = [
        *("--database", str(archive.path), "receive-knmi"),
        *("--station", "0-20000-0-06249", "--parameters", "ta,ff"),
        *("--live", "--seconds", "30", "--max-messages", "1"),
    ]
    assert observation_archive_cli.main(command) == 0
    output = capsys.readouterr().out
    assert "Connected  broker session present no" in output
    assert "Notification new  created  valid 2026-12-15T15:00:00Z  new work 1" in output
    assert (
        f"Acknowledged {qos}  Provider requests 0  QoS 0 deliveries {1 - qos}" in output
    )
    assert TEST_KEY not in output and "fictional-event-1" not in output
    stored, subscribed = archive.notification_session(knmi.SOURCE, NOW)
    assert subscribed and stored != CLIENT_ID
    assert transport[1].call_args.kwargs["client_id"] == stored
    assert log == (["ack 2 after 1 events"] if qos else [])
    monkeypatch.delenv(knmi.API_KEY_ENV)
    assert observation_archive_cli.main(command) == 1
    assert knmi.API_KEY_ENV in capsys.readouterr().err


# Failure classification and reconnect across sessions


def _fail_with(client: Mock, steps: list[Callable[[], object]], final: int) -> None:
    def tick(timeout: float) -> int:
        index = client.loop.call_count - 1
        if index < len(steps):
            steps[index]()
            return mqtt.MQTT_ERR_SUCCESS
        return final

    client.loop.side_effect = tick


@pytest.mark.parametrize(
    ("reason", "kind"),
    [
        (134, "permanent"),
        (135, "permanent"),
        (140, "permanent"),
        (137, "transient"),
        (136, "transient"),
        (133, "permanent"),
    ],
)
def test_connection_refusals_are_classified_for_reconnect(
    durable: tuple[Mock, ObservationArchive, list[str]], reason: int, kind: str
) -> None:
    client, archive, _ = durable
    run_steps(client, [lambda: connack(client, reason)])
    with pytest.raises(knmi.NotificationError) as failure:
        knmi.collect(
            knmi.SessionLimits(30, 1),
            CLIENT_ID,
            TEST_KEY,
            receiver(archive),
            lambda _: None,
        )
    assert failure.value.kind == kind


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (ssl.SSLCertVerificationError("secret certificate detail"), "permanent"),
        (ConnectionResetError("secret host detail"), "transient"),
        (TimeoutError(), "transient"),
    ],
)
def test_transport_errors_are_classified_without_leaking_details(
    durable: tuple[Mock, ObservationArchive, list[str]], error: Exception, kind: str
) -> None:
    client, archive, _ = durable
    client.loop.side_effect = error
    with pytest.raises(knmi.NotificationError) as failure:
        knmi.collect(
            knmi.SessionLimits(30, 1),
            CLIENT_ID,
            TEST_KEY,
            receiver(archive),
            lambda _: None,
        )
    assert failure.value.kind == kind and "secret" not in str(failure.value)


def test_connection_loss_is_transient_but_a_taken_over_session_is_not(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    client, archive, _ = durable
    _fail_with(
        client,
        [lambda: connack(client), lambda: suback(client, 1, 1)],
        mqtt.MQTT_ERR_CONN_LOST,
    )
    with pytest.raises(knmi.NotificationError) as lost:
        knmi.collect(
            knmi.SessionLimits(30, 1),
            CLIENT_ID,
            TEST_KEY,
            receiver(archive),
            lambda _: None,
        )
    assert lost.value.kind == "transient"
    client.loop.reset_mock()
    client.connect.reset_mock()

    def take_over() -> None:
        client.on_disconnect(client, None, Mock(), Mock(value=142), None)

    _fail_with(
        client,
        [lambda: connack(client), lambda: suback(client, 1, 1), take_over],
        mqtt.MQTT_ERR_CONN_LOST,
    )
    with pytest.raises(knmi.NotificationError) as taken:
        knmi.collect(
            knmi.SessionLimits(30, 1),
            CLIENT_ID,
            TEST_KEY,
            receiver(archive),
            lambda _: None,
        )
    assert taken.value.kind == "permanent" and "client ID" in str(taken.value)


def test_archive_failures_are_local_and_not_reconnected(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    client, archive, log = durable
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(
            """CREATE TRIGGER reject_write BEFORE INSERT ON notification_events
               BEGIN SELECT RAISE(ABORT, 'private disk failure'); END"""
        )
    run_steps(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, 1, 1),
            lambda: deliver(client, payload("created", "202612151500"), 2),
        ],
    )
    with pytest.raises(knmi.NotificationError) as failure:
        knmi.collect(
            knmi.SessionLimits(30, 1),
            CLIENT_ID,
            TEST_KEY,
            receiver(archive),
            lambda _: None,
        )
    assert failure.value.kind == "local" and log == []
    assert "private" not in str(failure.value)


def test_a_reconnect_resumes_the_session_and_commits_before_acknowledging_again(
    durable: tuple[Mock, ObservationArchive, list[str]],
) -> None:
    from habiwise.collection_session import SessionBudget, receive_with_reconnect

    client, archive, log = durable
    sink = receiver(archive)

    def resume() -> None:
        client.on_connect(client, None, mqtt.ConnectFlags(True), Mock(value=0), None)
        deliver(client, payload("created", "202612151500"), 3)  # unacknowledged earlier
        client.on_message(
            client,
            None,
            Mock(
                topic=knmi.TOPICS[0],
                payload=json.dumps(
                    event("created", "202612151510") | {"id": "second"}
                ).encode(),
                qos=1,
                dup=False,
                retain=False,
                mid=4,
            ),
        )

    _fail_with(
        client,
        [
            lambda: connack(client),
            lambda: suback(client, 1, 1),
            lambda: deliver(client, payload("created", "202612151500"), 2),
        ],
        mqtt.MQTT_ERR_CONN_LOST,
    )
    attempts = [0]

    def attempt(
        limits: knmi.SessionLimits, emit: Callable[[dict[str, object]], None]
    ) -> None:
        attempts[0] += 1
        if attempts[0] == 2:
            client.loop.side_effect = _after_loss(client, resume)
        knmi.collect(limits, CLIENT_ID, TEST_KEY, sink, emit)

    records: list[dict[str, object]] = []
    failures: list[tuple[str, int]] = []
    result = receive_with_reconnect(
        attempt,
        SessionBudget(seconds=30, messages=3, connections=3),
        knmi_refresh.RECONNECT_POLICY,
        record_failure=lambda kind, count: failures.append((kind, count)),
        emit=records.append,
        rng=__import__("random").Random(1),
        sleep=lambda seconds: None,
    )
    assert result.stop == "message_limit" and result.attempts == 2
    assert result.resumed == [False, True] and failures == [("transient", 1)]
    statuses = [record["status"] for record in records]
    assert statuses.count("duplicate") == 1 and statuses.count("new") == 2
    summary = archive.collection_summary(knmi.SOURCE, NOW, EVENT_POLICY)
    assert (summary.events, summary.deliveries) == (2, 3)
    assert log == [
        "ack 2 after 1 events",
        "ack 3 after 1 events",
        "ack 4 after 2 events",
    ]
    client.subscribe.assert_called_once()
    assert all(
        call.kwargs["clean_start"] is False for call in client.connect.call_args_list
    )
    session = archive.collection_summary(knmi.SOURCE, NOW, EVENT_POLICY).session
    assert session is not None and session.failures == 0


def _after_loss(client: Mock, resume: Callable[[], object]) -> Callable[[float], int]:
    calls = [0]

    def tick(timeout: float) -> int:
        calls[0] += 1
        if calls[0] == 1:
            resume()
        return mqtt.MQTT_ERR_SUCCESS

    return tick
