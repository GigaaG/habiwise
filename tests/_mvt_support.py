"""Build small Mapbox vector tiles and a fake PDOK opener for the base-map tests."""

import gzip
import struct
from collections.abc import Sequence
from typing import Any
from urllib.error import HTTPError

Pt = tuple[int, int]


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _field(number: int, wire: int, payload: bytes) -> bytes:
    key = _varint(number << 3 | wire)
    return key + (_varint(len(payload)) + payload if wire == 2 else payload)


def _zig(value: int) -> int:
    return (value << 1) ^ (value >> 63)


def _geometry(parts: Sequence[Sequence[Pt]], kind: int) -> bytes:
    commands: list[int] = []
    x = y = 0
    for part in parts:
        first, rest = part[0], list(part[1:])
        if kind == 3 and rest and rest[-1] == first:
            rest = rest[:-1]
        commands += [1 | 1 << 3, _zig(first[0] - x), _zig(first[1] - y)]
        x, y = first
        if kind != 1:
            commands.append(2 | len(rest) << 3)
            for px, py in rest:
                commands += [_zig(px - x), _zig(py - y)]
                x, y = px, py
            if kind == 3:
                commands.append(7 | 1 << 3)
    return b"".join(_varint(c) for c in commands)


def layer(
    name: str,
    kind: str,
    features: Sequence[tuple[dict[str, Any], Sequence[Sequence[Pt]]]],
    extent: int = 4096,
) -> bytes:
    keys: list[str] = []
    values: list[Any] = []
    encoded = b""
    kinds = {"point": 1, "line": 2, "polygon": 3}
    for properties, parts in features:
        tags: list[int] = []
        for key, value in properties.items():
            if key not in keys:
                keys.append(key)
            if value not in values:
                values.append(value)
            tags += [keys.index(key), values.index(value)]
        body = _field(2, 2, b"".join(_varint(t) for t in tags))
        body += _field(3, 0, _varint(kinds[kind]))
        body += _field(4, 2, _geometry(parts, kinds[kind]))
        encoded += _field(2, 2, body)
    out = _field(1, 2, name.encode()) + encoded
    for key in keys:
        out += _field(3, 2, key.encode())
    for value in values:
        if isinstance(value, str):
            out += _field(4, 2, _field(1, 2, value.encode()))
        elif isinstance(value, float):
            out += _field(4, 2, _field(3, 1, struct.pack("<d", value)))
        else:
            out += _field(4, 2, _field(4, 0, _varint(value)))
    out += _field(5, 0, _varint(extent)) + _field(15, 0, _varint(2))
    return _field(3, 2, out)


def sample_tile() -> bytes:
    """Land, a lake, a motorway, a town, a lake name and a motorway number."""
    square = [(0, 0), (4096, 0), (4096, 4096), (0, 4096), (0, 0)]
    lake = [(1500, 1500), (2600, 1500), (2600, 2600), (1500, 2600), (1500, 1500)]
    return (
        layer(
            "nederland", "polygon", [({"vistext": "onderlegger Nederland"}, [square])]
        )
        + layer("waterdeelvlak", "polygon", [({"vistext": "meer, plas"}, [lake])])
        + layer(
            "wegdeellijn",
            "line",
            [
                ({"vistext": "autosnelweg"}, [[(0, 3000), (4096, 3100)]]),
                ({"vistext": "straat"}, [[(0, 500), (4096, 600)]]),
            ],
        )
        + layer(
            "annotaties",
            "point",
            [
                (
                    {"vistext": "plaatsnamen", "label": "Teststad", "size": 10.0},
                    [[(1000, 1000)]],
                ),
                ({"vistext": "A-wegnummers", "label": "A99"}, [[(2000, 3050)]]),
            ],
        )
        + layer(
            "waterdeelvlak_label",
            "polygon",
            [({"naam": "Testmeer", "area": 5e7}, [lake])],
        )
    )


class _Response:
    def __init__(self, data: bytes) -> None:
        self.status = 200
        self._data = data

    def read(self, limit: int = -1) -> bytes:
        return self._data[: limit if limit >= 0 else None]

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class TileOpener:
    """Serves one synthetic tile (gzip-compressed, as PDOK does) for every request."""

    def __init__(
        self, data: bytes | None = None, *, fail: int | Exception | None = None
    ):
        self.data = gzip.compress(data if data is not None else sample_tile())
        self.fail = fail
        self.requests: list[Any] = []

    def __call__(self, request: Any, timeout: float) -> _Response:
        self.requests.append(request)
        if isinstance(self.fail, Exception):
            raise self.fail
        if isinstance(self.fail, int):
            raise HTTPError(request.full_url, self.fail, "x", {}, None)  # type: ignore[arg-type]
        return _Response(self.data)

    @property
    def urls(self) -> list[str]:
        return [request.full_url for request in self.requests]
