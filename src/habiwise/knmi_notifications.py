"""Bounded diagnostic and durable receipt of KNMI ten-minute MQTT file notifications."""

import hashlib
import json
import re
import ssl
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Protocol
from uuid import UUID

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from habiwise import _credentials as credentials
from habiwise import time_integrity
from habiwise.event_collection import ProviderEvent, Receipt, ReceiptDeferred
from habiwise.knmi_edr import HISTORY_START, HISTORY_STEP
from habiwise.recovery import LOCAL, PERMANENT, TRANSIENT
from habiwise.time_integrity import Operation

API_KEY_ENV = credentials.NOTIFICATION_API_KEY_ENV
# The one supported delivery limit for a reception session and for the delivery
# budget of a collection session, which is a sum of such sessions.
MAX_MESSAGES = 100
DATASET = "10-minute-in-situ-meteorological-observations"
VERSION = "1.0"
_EVENT_TYPES = ("created", "updated")
TOPICS = tuple(
    f"dataplatform/file/v1/{DATASET}/{VERSION}/{kind}" for kind in _EVENT_TYPES
)
_TYPES_BY_TOPIC = dict(zip(TOPICS, _EVENT_TYPES, strict=True))
SOURCE = f"KNMI notification/{DATASET}/{VERSION}"
# KNMI documents a maximum of 24 hours for sessions and undelivered messages.
SESSION_EXPIRY_SECONDS = 86_400
HOST = "mqtt.dataplatform.knmi.nl"
PORT = 443
WEBSOCKET_PATH = "/mqtt"
_MAX_PAYLOAD = 8192
_HANDSHAKE_SECONDS = 15
# CONNACK reason codes for a busy or unavailable broker; others will not improve.
_TRANSIENT_CONNACK = (128, 131, 136, 137, 151, 159)
_SESSION_TAKEN_OVER = 142
_FILE = re.compile(r"KMDS__OPER_P___10M_OBS_L2_([0-9]{11}0)\.nc")
_UTC_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)"
)


class NotificationError(ValueError):
    """A fixed diagnostic safe to report without provider response text.

    The kind tells a supervisor whether reconnecting can help.
    """

    kind = PERMANENT


class TransientError(NotificationError):
    """A network or broker condition that may pass: reconnect with backoff."""

    kind = TRANSIENT


class ReceiptError(NotificationError):
    """Local persistence failed, so the delivery stays unacknowledged."""

    kind = LOCAL


@dataclass(frozen=True, slots=True)
class SessionLimits:
    seconds: int = 1800
    messages: int = 3

    def __post_init__(self) -> None:
        if type(self.seconds) is not int or not 1 <= self.seconds <= 1800:
            raise NotificationError("Choose a session duration from 1 to 1800 seconds.")
        if type(self.messages) is not int or not 1 <= self.messages <= MAX_MESSAGES:
            raise NotificationError(f"Choose a message limit from 1 to {MAX_MESSAGES}.")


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


def parse_notification(
    topic: str, payload: bytes | bytearray, *, received_at: datetime | None = None
) -> FileNotification:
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
        start = valid_at - HISTORY_STEP
    except (ValueError, OverflowError):
        raise NotificationError("Invalid timestamp in notification filename.") from None
    received_at = received_at if received_at is not None else _utc_now()
    if valid_at < HISTORY_START or valid_at - received_at > HISTORY_STEP:
        raise NotificationError(
            "Notification validity is outside the KNMI collection window."
        )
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
    return time_integrity.now()


def fingerprint(notification: FileNotification) -> str:
    """Hash the CloudEvents source and ID pair without retaining raw values."""
    identity = [notification.source, notification.event_id]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()


def provider_event(notification: FileNotification) -> ProviderEvent:
    return ProviderEvent(
        SOURCE,
        fingerprint(notification),
        notification.event_type,
        notification.filename,
        notification.interval_start,
        notification.valid_at,
        notification.event_time,
    )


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
    return {
        "status": "notification",
        **delivery,
        "dataset": DATASET,
        "dataset_version": VERSION,
        "spec_version": event.spec_version,
        "event_type": event.event_type,
        "event_fingerprint": fingerprint(event),
        "event_time": event.event_time.isoformat() if event.event_time else None,
        "filename": event.filename,
        "interval_start": event.interval_start.isoformat(),
        "valid_at": event.valid_at.isoformat(),
    }


def _client(client_id: str) -> mqtt.Client:
    return mqtt.Client(
        CallbackAPIVersion.VERSION2,
        client_id=client_id,
        protocol=mqtt.MQTTv5,
        transport="websockets",
        reconnect_on_failure=False,
    )


def _start(
    client: mqtt.Client,
    api_key: str,
    limits: SessionLimits,
    *,
    clean_start: bool,
    expiry: int,
) -> None:
    """Configure verified TLS, WebSockets and authentication, then connect once."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    client.tls_set_context(context)
    client.ws_set_options(path=WEBSOCKET_PATH, headers={"User-Agent": "Habiwise"})
    client.username_pw_set("token", api_key)
    client.connect_timeout = min(5.0, float(limits.seconds))
    connect_properties = Properties(PacketTypes.CONNECT)  # type: ignore[no-untyped-call]
    connect_properties.SessionExpiryInterval = expiry
    connect_properties.ReceiveMaximum = 1
    connect_properties.MaximumPacketSize = _MAX_PAYLOAD + 1024
    # The last check before the connection. paho runs here, in the command's own
    # thread, and never reconnects by itself (reconnect_on_failure is off), so
    # every connection attempt passes through this line. It cannot be atomic with
    # the socket being opened.
    time_integrity.check_dispatch(Operation.RECEIVE, "mqtt", transport=True)
    if (
        client.connect(
            HOST,
            PORT,
            keepalive=60,
            clean_start=clean_start,
            properties=connect_properties,
        )
        != mqtt.MQTT_ERR_SUCCESS
    ):
        raise TransientError("KNMI MQTT connection could not be started.")


def _close(client: mqtt.Client) -> None:
    with suppress(OSError, ValueError):
        client.disconnect()
    if (connection_socket := client.socket()) is not None:
        with suppress(OSError):
            connection_socket.close()


def _check_connack(reason: ReasonCode) -> None:
    if reason.value in (134, 135, 140):
        raise NotificationError("KNMI MQTT authentication rejected the connection.")


def receive(
    limits: SessionLimits,
    client_id: str,
    api_key: str,
    emit: Callable[[dict[str, object]], None],
) -> None:
    """Run one clean session and emit bounded summaries outside MQTT callbacks."""
    _validate_connection(client_id, api_key)
    client = _client(client_id)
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
        _check_connack(reason)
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
        _start(client, api_key, limits, clean_start=True, expiry=0)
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
        _close(client)


class NotificationSink(Protocol):
    """Local durable receipt used by the production session."""

    def connected(self, session_present: bool) -> bool: ...

    def subscribed(self) -> None: ...

    def persist(self, event: ProviderEvent, received_at: datetime) -> Receipt: ...

    def reject(self, received_at: datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class _Delivery:
    topic: str
    payload: bytes
    mid: int
    qos: int
    duplicate: bool


def collect(
    limits: SessionLimits,
    client_id: str,
    api_key: str,
    sink: NotificationSink,
    emit: Callable[[dict[str, object]], None],
) -> None:
    """Persist each delivery durably, then acknowledge it, in one resumable session.

    The session uses clean start off and a bounded expiry, so a delivery left
    unacknowledged after a local failure or the message limit is redelivered
    when the same client ID connects again within the broker retention period.
    MQTT callbacks only buffer deliveries. Parsing, SQLite and acknowledgement
    run in the loop body after each network iteration.
    """
    _validate_connection(client_id, api_key)
    client = _client(client_id)
    client.manual_ack_set(True)
    phase = "connection"
    deadline = monotonic() + limits.seconds
    phase_deadline = min(deadline, monotonic() + _HANDSHAKE_SECONDS)
    subscription_mid: int | None = None
    connections: list[bool] = []
    granted: list[int] = []
    deliveries: list[_Delivery] = []
    disconnects: list[int] = []
    stored = 0

    def on_connect(
        connection: mqtt.Client,
        _: object,
        flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        properties: Properties | None,
    ) -> None:
        _check_connack(reason)
        if phase != "connection" or reason.value != 0 or connections:
            failure = (
                TransientError
                if reason.value in _TRANSIENT_CONNACK
                else NotificationError
            )
            raise failure("KNMI MQTT connection was rejected or unexpected.")
        connections.append(flags.session_present)

    def on_disconnect(
        connection: mqtt.Client,
        _: object,
        flags: mqtt.DisconnectFlags,
        reason: ReasonCode,
        properties: Properties | None,
    ) -> None:
        disconnects.append(reason.value)

    def on_subscribe(
        connection: mqtt.Client,
        _: object,
        mid: int,
        reasons: list[ReasonCode],
        properties: Properties | None,
    ) -> None:
        codes = [code.value for code in reasons]
        if (
            phase != "subscription"
            or mid != subscription_mid
            or len(codes) != len(TOPICS)
            or any(qos not in (0, 1) for qos in codes)
        ):
            raise NotificationError(
                "KNMI MQTT subscription was rejected or unexpected."
            )
        granted.extend(codes)

    def on_message(
        connection: mqtt.Client, _: object, message: mqtt.MQTTMessage
    ) -> None:
        # A resumed session can deliver queued messages right after CONNACK.
        if connections and len(deliveries) < limits.messages:
            deliveries.append(
                _Delivery(
                    message.topic,
                    bytes(message.payload),
                    message.mid,
                    message.qos,
                    message.dup,
                )
            )

    def acknowledge(delivery: _Delivery) -> None:
        if delivery.qos == 0:
            return
        if client.ack(delivery.mid, delivery.qos) != mqtt.MQTT_ERR_SUCCESS:
            raise TransientError(
                "KNMI MQTT acknowledgement could not be sent after durable receipt."
            )

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    try:
        _start(
            client, api_key, limits, clean_start=False, expiry=SESSION_EXPIRY_SECONDS
        )
        while (remaining := phase_deadline - monotonic()) > 0:
            result = client.loop(timeout=min(1.0, remaining))
            if phase == "connection" and connections:
                present = connections[0]
                try:
                    resubscribe = sink.connected(present)
                except ValueError as error:
                    raise _receipt_error(
                        error, "The archive could not record the MQTT session."
                    ) from None
                emit({"status": "connected", "session_present": present})
                if resubscribe:
                    phase = "subscription"
                    phase_deadline = min(deadline, monotonic() + _HANDSHAKE_SECONDS)
                    code, subscription_mid = client.subscribe(
                        [(topic, 1) for topic in TOPICS]
                    )
                    if code != mqtt.MQTT_ERR_SUCCESS:
                        raise TransientError(
                            "KNMI MQTT subscription could not be sent."
                        )
                else:
                    phase, phase_deadline = "receiving", deadline
                    emit({"status": "resumed"})
            if phase == "subscription" and granted:
                try:
                    sink.subscribed()
                except ValueError as error:
                    raise _receipt_error(
                        error, "The archive could not record the MQTT subscription."
                    ) from None
                phase, phase_deadline = "receiving", deadline
                emit(
                    {
                        "status": "subscribed",
                        "granted_qos": dict(zip(TOPICS, granted, strict=True)),
                        "durable": all(qos == 1 for qos in granted),
                    }
                )
            for delivery in deliveries:
                if stored >= limits.messages:
                    break  # Left unacknowledged for redelivery in a later session.
                received_at = _utc_now()
                record: dict[str, object] = {
                    "received_at": received_at.isoformat(),
                    "qos": delivery.qos,
                    "duplicate": delivery.duplicate,
                }
                try:
                    notification = parse_notification(
                        delivery.topic, delivery.payload, received_at=received_at
                    )
                except NotificationError as error:
                    try:
                        sink.reject(received_at)
                    except ValueError as failure:
                        raise _receipt_error(
                            failure,
                            "The archive could not record a rejected delivery. "
                            "It was not acknowledged.",
                        ) from None
                    acknowledge(delivery)
                    emit({"status": "rejected", **record, "reason": str(error)})
                else:
                    try:
                        receipt = sink.persist(
                            provider_event(notification), received_at
                        )
                    except ValueError as error:
                        raise _receipt_error(
                            error,
                            "The archive could not record a notification. "
                            "It was not acknowledged and can be redelivered.",
                        ) from None
                    acknowledge(delivery)
                    emit(
                        {
                            "status": receipt.outcome,
                            **record,
                            "event_type": notification.event_type,
                            "event_fingerprint": fingerprint(notification),
                            "valid_at": notification.valid_at.isoformat(),
                            "new_work": receipt.new_work,
                            "reactivated_work": receipt.reactivated_work,
                            "merged_work": receipt.merged_work,
                            "invalid_work": receipt.invalid_work,
                        }
                    )
                stored += 1
            deliveries.clear()
            if result != mqtt.MQTT_ERR_SUCCESS:
                if _SESSION_TAKEN_OVER in disconnects:
                    raise NotificationError(
                        "Another client is using this archive's MQTT client ID."
                    )
                raise TransientError(f"KNMI MQTT transport ended during {phase}.")
            if stored >= limits.messages:
                emit({"status": "message_limit", "received": stored})
                return
        if phase != "receiving":
            raise TransientError(f"KNMI MQTT {phase} timed out.")
        emit({"status": "timed_out", "received": stored})
    except KeyboardInterrupt:
        emit({"status": "interrupted", "received": stored})
    except TimeoutError:
        raise TransientError(f"KNMI MQTT {phase} timed out.") from None
    except NotificationError:
        raise
    except ssl.SSLCertVerificationError:
        raise NotificationError(
            "The KNMI MQTT server certificate could not be verified."
        ) from None
    except OSError:
        raise TransientError(f"KNMI MQTT transport failed during {phase}.") from None
    except (ValueError, RecursionError):
        raise NotificationError(f"KNMI MQTT transport failed during {phase}.") from None
    finally:
        _close(client)


def _receipt_error(error: ValueError, fallback: str) -> ReceiptError:
    if isinstance(error, ReceiptDeferred):
        return ReceiptError(
            f"{error.diagnostic} No PUBACK was sent for uncommitted deliveries."
        )
    return ReceiptError(fallback)
