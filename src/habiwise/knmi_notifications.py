"""Bounded diagnostic access to KNMI ten-minute MQTT file notifications."""

import hashlib
import json
import re
import ssl
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

API_KEY_ENV = "HABIWISE_KNMI_NOTIFICATION_API_KEY"
DATASET = "10-minute-in-situ-meteorological-observations"
VERSION = "1.0"
_EVENT_TYPES = ("created", "updated")
TOPICS = tuple(
    f"dataplatform/file/v1/{DATASET}/{VERSION}/{kind}" for kind in _EVENT_TYPES
)
_TYPES_BY_TOPIC = dict(zip(TOPICS, _EVENT_TYPES, strict=True))
HOST = "mqtt.dataplatform.knmi.nl"
PORT = 443
WEBSOCKET_PATH = "/mqtt"
_MAX_PAYLOAD = 8192
_HANDSHAKE_SECONDS = 15
_FILE = re.compile(r"KMDS__OPER_P___10M_OBS_L2_([0-9]{11}0)\.nc")
_UTC_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)"
)


class NotificationError(ValueError):
    """A fixed diagnostic safe to report without provider response text."""


@dataclass(frozen=True, slots=True)
class SessionLimits:
    seconds: int = 1800
    messages: int = 3

    def __post_init__(self) -> None:
        if type(self.seconds) is not int or not 1 <= self.seconds <= 1800:
            raise NotificationError("Choose a session duration from 1 to 1800 seconds.")
        if type(self.messages) is not int or not 1 <= self.messages <= 100:
            raise NotificationError("Choose a message limit from 1 to 100.")


@dataclass(frozen=True, slots=True)
class FileNotification:
    event_type: str
    spec_version: str
    source: str
    event_id: str
    event_time: datetime | None
    filename: str
    interval_start: datetime
    valid_at: datetime


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _invalid_constant(_: str) -> object:
    raise ValueError


def _provider_time(event: dict[str, object]) -> datetime | None:
    if "time" not in event:
        return None
    value = event["time"]
    if isinstance(value, str) and _UTC_TIME.fullmatch(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    raise NotificationError("Invalid provider event timestamp.")


def parse_notification(topic: str, payload: bytes | bytearray) -> FileNotification:
    """Read the documented FileEvent fields for the one supported dataset."""
    kind = _TYPES_BY_TOPIC.get(topic)
    if kind is None:
        raise NotificationError("Unexpected notification topic.")
    if len(payload) > _MAX_PAYLOAD:
        raise NotificationError("Notification exceeded the payload size limit.")
    try:
        event = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_invalid_constant,
        )
    except (ValueError, RecursionError):
        raise NotificationError("Invalid notification JSON.") from None
    if not isinstance(event, dict):
        raise NotificationError("Expected a notification JSON object.")
    if event.get("type") != f"nl.knmi.dataplatform.file.{kind}.v1":
        raise NotificationError("Unexpected notification event type.")
    spec_version = event.get("specversion")
    if not isinstance(spec_version, str) or spec_version not in ("1.0", "1.0.0"):
        raise NotificationError("Unexpected notification specversion.")
    data = event.get("data")
    if (
        not isinstance(data, dict)
        or data.get("datasetName") != DATASET
        or data.get("datasetVersion") != VERSION
    ):
        raise NotificationError("Unexpected notification dataset or dataset version.")
    source, identity = event.get("source"), event.get("id")
    if (
        not isinstance(source, str)
        or not source
        or not isinstance(identity, str)
        or not identity
    ):
        raise NotificationError("Invalid notification event identity.")
    filename = data.get("filename")
    match = _FILE.fullmatch(filename) if isinstance(filename, str) else None
    if match is None:
        raise NotificationError("Unexpected notification filename.")
    try:
        valid_at = datetime.strptime(match[1], "%Y%m%d%H%M").replace(tzinfo=UTC)
        start = valid_at - timedelta(minutes=10)
    except (ValueError, OverflowError):
        raise NotificationError("Invalid timestamp in notification filename.") from None
    return FileNotification(
        kind,
        spec_version,
        source,
        identity,
        _provider_time(event),
        match[0],
        start,
        valid_at,
    )


def _validate_connection(client_id: str, api_key: str) -> None:
    if not api_key:
        raise NotificationError(f"Set the {API_KEY_ENV} environment variable.")
    if len(api_key) > 65535 or not all(33 <= ord(char) <= 126 for char in api_key):
        raise NotificationError(f"{API_KEY_ENV} contains invalid characters or length.")
    try:
        identifier = UUID(client_id)
    except ValueError:
        identifier = None
    if identifier is None or identifier.version != 4 or str(identifier) != client_id:
        raise NotificationError("Provide a canonical UUID4 with --client-id.")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _summarize(message: mqtt.MQTTMessage) -> dict[str, object]:
    delivery = {
        "received_at": _utc_now().isoformat(),
        "qos": message.qos,
        "duplicate": message.dup,
        "retained": message.retain,
        "payload_bytes": len(message.payload),
    }
    try:
        event = parse_notification(message.topic, message.payload)
    except NotificationError as error:
        return {"status": "rejected", **delivery, "reason": str(error)}
    identity = json.dumps([event.source, event.event_id], ensure_ascii=True).encode()
    return {
        "status": "notification",
        **delivery,
        "dataset": DATASET,
        "dataset_version": VERSION,
        "spec_version": event.spec_version,
        "event_type": event.event_type,
        "event_fingerprint": hashlib.sha256(identity).hexdigest(),
        "event_time": event.event_time.isoformat() if event.event_time else None,
        "filename": event.filename,
        "interval_start": event.interval_start.isoformat(),
        "valid_at": event.valid_at.isoformat(),
    }


def receive(
    limits: SessionLimits,
    client_id: str,
    api_key: str,
    emit: Callable[[dict[str, object]], None],
) -> None:
    """Run one clean session and emit bounded summaries outside MQTT callbacks."""
    _validate_connection(client_id, api_key)
    client = mqtt.Client(
        CallbackAPIVersion.VERSION2,
        client_id=client_id,
        protocol=mqtt.MQTTv5,
        transport="websockets",
        reconnect_on_failure=False,
    )
    phase = "connection"
    deadline = monotonic() + limits.seconds
    phase_deadline = min(deadline, monotonic() + _HANDSHAKE_SECONDS)
    subscription_mid: int | None = None
    received = 0
    diagnostics: list[dict[str, object]] = []
    pending: list[dict[str, object]] = []

    def on_connect(
        connection: mqtt.Client,
        _: object,
        flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        properties: Properties | None,
    ) -> None:
        nonlocal phase, phase_deadline, subscription_mid
        if reason.value in (134, 135, 140):
            raise NotificationError("KNMI MQTT authentication rejected the connection.")
        if phase != "connection" or reason.value != 0 or flags.session_present:
            raise NotificationError("KNMI MQTT connection was rejected or unexpected.")
        diagnostics.append({"status": "connected"})
        phase = "subscription"
        phase_deadline = min(deadline, monotonic() + _HANDSHAKE_SECONDS)
        result, subscription_mid = connection.subscribe(
            [(topic, 1) for topic in TOPICS]
        )
        if result != mqtt.MQTT_ERR_SUCCESS:
            raise NotificationError("KNMI MQTT subscription could not be sent.")

    def on_subscribe(
        connection: mqtt.Client,
        _: object,
        mid: int,
        reasons: list[ReasonCode],
        properties: Properties | None,
    ) -> None:
        nonlocal phase, phase_deadline
        granted = [code.value for code in reasons]
        if (
            phase != "subscription"
            or mid != subscription_mid
            or len(granted) != len(TOPICS)
            or any(qos not in (0, 1) for qos in granted)
        ):
            raise NotificationError(
                "KNMI MQTT subscription was rejected or unexpected."
            )
        phase = "receiving"
        phase_deadline = deadline
        diagnostics.append(
            {
                "status": "subscribed",
                "granted_qos": dict(zip(TOPICS, granted, strict=True)),
            }
        )

    def on_message(
        connection: mqtt.Client, _: object, message: mqtt.MQTTMessage
    ) -> None:
        nonlocal received
        if (
            phase != "connection"
            and received < limits.messages
            and monotonic() < deadline
        ):
            pending.append(_summarize(message))
            received += 1

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    try:
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        client.tls_set_context(context)
        client.ws_set_options(path=WEBSOCKET_PATH, headers={"User-Agent": "Habiwise"})
        client.username_pw_set("token", api_key)
        client.connect_timeout = min(5.0, float(limits.seconds))
        connect_properties = Properties(PacketTypes.CONNECT)  # type: ignore[no-untyped-call]
        connect_properties.SessionExpiryInterval = 0
        connect_properties.ReceiveMaximum = 1
        connect_properties.MaximumPacketSize = _MAX_PAYLOAD + 1024
        if (
            client.connect(
                HOST,
                PORT,
                keepalive=60,
                clean_start=True,
                properties=connect_properties,
            )
            != mqtt.MQTT_ERR_SUCCESS
        ):
            raise NotificationError("KNMI MQTT connection could not be started.")
        while (remaining := phase_deadline - monotonic()) > 0:
            result = client.loop(timeout=min(1.0, remaining))
            for record in diagnostics:
                emit(record)
            diagnostics.clear()
            if phase == "receiving":
                for record in pending:
                    emit(record)
                pending.clear()
            if result != mqtt.MQTT_ERR_SUCCESS:
                raise NotificationError(f"KNMI MQTT transport ended during {phase}.")
            if phase == "receiving" and received >= limits.messages:
                emit({"status": "message_limit", "received": received})
                return
        if phase != "receiving":
            raise NotificationError(f"KNMI MQTT {phase} timed out.")
        emit({"status": "timed_out", "received": received})
    except KeyboardInterrupt:
        emit({"status": "interrupted", "received": received})
    except TimeoutError:
        raise NotificationError(f"KNMI MQTT {phase} timed out.") from None
    except NotificationError:
        raise
    except (OSError, ValueError, RecursionError):
        raise NotificationError(f"KNMI MQTT transport failed during {phase}.") from None
    finally:
        with suppress(OSError, ValueError):
            client.disconnect()
        if (connection_socket := client.socket()) is not None:
            with suppress(OSError):
                connection_socket.close()
