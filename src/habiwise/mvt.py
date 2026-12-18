"""A minimal Mapbox Vector Tile decoder (specification 2.1), standard library only.

Decodes layers, features, properties and geometry in tile coordinates. It reads
only what the basemap needs and ignores unknown fields. Tiles are untrusted
input: every length and count is bounded and malformed data raises `MvtError`.
"""

from collections.abc import Iterator
from dataclasses import dataclass

MAX_BYTES = 4 * 1024 * 1024
MAX_FEATURES = 200_000
MAX_VERTICES = 2_000_000

Point = tuple[int, int]


class MvtError(ValueError):
    """The tile is not a well-formed vector tile."""


@dataclass(frozen=True)
class Feature:
    kind: str  # "point", "line" or "polygon"
    properties: dict[str, object]
    # Points: one list of one-vertex parts. Lines: open parts. Polygons: rings.
    parts: tuple[tuple[Point, ...], ...]


@dataclass(frozen=True)
class Layer:
    name: str
    extent: int
    features: tuple[Feature, ...]


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(data) or shift > 63:
            raise MvtError("truncated varint")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def _fields(data: bytes) -> Iterator[tuple[int, int, int | bytes]]:
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(data, pos)
            yield number, wire, value
        elif wire == 2:
            size, pos = _varint(data, pos)
            if pos + size > len(data):
                raise MvtError("truncated field")
            yield number, wire, data[pos : pos + size]
            pos += size
        elif wire == 1:
            if pos + 8 > len(data):
                raise MvtError("truncated field")
            yield number, wire, data[pos : pos + 8]
            pos += 8
        elif wire == 5:
            if pos + 4 > len(data):
                raise MvtError("truncated field")
            yield number, wire, data[pos : pos + 4]
            pos += 4
        else:
            raise MvtError("unsupported wire type")


def _packed(data: bytes) -> list[int]:
    values: list[int] = []
    pos = 0
    while pos < len(data):
        value, pos = _varint(data, pos)
        values.append(value)
    return values


def _zigzag(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


def _value(data: bytes) -> object:
    import struct

    for number, wire, raw in _fields(data):
        if number == 1 and isinstance(raw, bytes):
            return raw.decode("utf-8", "replace")
        if number == 2 and isinstance(raw, bytes):
            return struct.unpack("<f", raw)[0]
        if number == 3 and isinstance(raw, bytes):
            return struct.unpack("<d", raw)[0]
        if number in (4, 5) and isinstance(raw, int):
            return raw
        if number == 6 and isinstance(raw, int):
            return _zigzag(raw)
        if number == 7 and isinstance(raw, int):
            return bool(raw)
    return None


def _geometry(
    commands: list[int], kind: str, budget: list[int]
) -> tuple[tuple[Point, ...], ...]:
    parts: list[list[Point]] = []
    current: list[Point] = []
    x = y = 0
    i = 0
    while i < len(commands):
        header = commands[i]
        i += 1
        command, count = header & 7, header >> 3
        if command in (1, 2):
            if i + 2 * count > len(commands):
                raise MvtError("truncated geometry")
            for _ in range(count):
                x += _zigzag(commands[i])
                y += _zigzag(commands[i + 1])
                i += 2
                budget[0] -= 1
                if budget[0] < 0:
                    raise MvtError("too many vertices")
                if command == 1:
                    if current:
                        parts.append(current)
                    current = [(x, y)]
                else:
                    current.append((x, y))
        elif command == 7:
            if current and kind == "polygon" and current[0] != current[-1]:
                current.append(current[0])
        else:
            raise MvtError("unknown geometry command")
    if current:
        parts.append(current)
    return tuple(tuple(part) for part in parts)


_KINDS = {1: "point", 2: "line", 3: "polygon"}


def _feature(
    data: bytes, keys: list[str], values: list[object], budget: list[int]
) -> Feature | None:
    kind = ""
    tags: list[int] = []
    commands: list[int] = []
    for number, wire, raw in _fields(data):
        if number == 2 and isinstance(raw, bytes):
            tags = _packed(raw)
        elif number == 3 and isinstance(raw, int):
            kind = _KINDS.get(raw, "")
        elif number == 4 and isinstance(raw, bytes):
            commands = _packed(raw)
    if not kind:
        return None
    properties: dict[str, object] = {}
    for k, v in zip(tags[0::2], tags[1::2], strict=False):
        if k < len(keys) and v < len(values):
            properties[keys[k]] = values[v]
    return Feature(kind, properties, _geometry(commands, kind, budget))


def decode(data: bytes) -> dict[str, Layer]:
    """Layers of one tile by name."""
    if len(data) > MAX_BYTES:
        raise MvtError("tile too large")
    layers: dict[str, Layer] = {}
    budget = [MAX_VERTICES]
    features_left = MAX_FEATURES
    for number, _wire, raw in _fields(data):
        if number != 3 or not isinstance(raw, bytes):
            continue
        name = ""
        extent = 4096
        keys: list[str] = []
        values: list[object] = []
        encoded: list[bytes] = []
        for n, _w, item in _fields(raw):
            if n == 1 and isinstance(item, bytes):
                name = item.decode("utf-8", "replace")
            elif n == 2 and isinstance(item, bytes):
                encoded.append(item)
            elif n == 3 and isinstance(item, bytes):
                keys.append(item.decode("utf-8", "replace"))
            elif n == 4 and isinstance(item, bytes):
                values.append(_value(item))
            elif n == 5 and isinstance(item, int):
                extent = item
        features_left -= len(encoded)
        if features_left < 0:
            raise MvtError("too many features")
        found = [_feature(item, keys, values, budget) for item in encoded]
        layers[name] = Layer(name, extent, tuple(f for f in found if f is not None))
    return layers
