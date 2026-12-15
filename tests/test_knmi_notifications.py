import json
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import Mock

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion

from habiwise import knmi_edr
from habiwise import knmi_notification_cli as cli
from habiwise import knmi_notifications as knmi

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
    notification = knmi.parse_notification(knmi.TOPICS[1], payload("updated", stamp))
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
