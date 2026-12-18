"""Dutch Rijksdriehoek (EPSG:28992) to WGS84, with the RDNAP approximation formulas.

Schreutelkamp and Strang van Hees, "Benaderingsformules voor de transformatie
tussen RD en ETRS89" (2001): polynomial series around Amersfoort, good to about a
metre inside the Netherlands, which is far finer than any map drawn here. The
inverse is found by Newton iteration on the same polynomials, so the two
directions agree.
"""

ORIGIN_X, ORIGIN_Y = 155_000.0, 463_000.0
ORIGIN_LAT, ORIGIN_LON = 52.15517440, 5.38720621

_LAT = {
    (0, 1): 3235.65389,
    (2, 0): -32.58297,
    (0, 2): -0.24750,
    (2, 1): -0.84978,
    (0, 3): -0.06550,
    (2, 2): -0.01709,
    (1, 0): -0.00738,
    (4, 0): 0.00530,
    (2, 3): -0.00039,
    (4, 1): 0.00033,
    (1, 1): -0.00012,
}
_LON = {
    (1, 0): 5260.52916,
    (1, 1): 105.94684,
    (1, 2): 2.45656,
    (3, 0): -0.81885,
    (1, 3): 0.05594,
    (3, 1): -0.05607,
    (0, 1): 0.01199,
    (3, 2): -0.00256,
    (1, 4): 0.00128,
    (0, 2): 0.00022,
    (2, 0): -0.00022,
    (5, 0): 0.00026,
}


def to_wgs84(x: float, y: float) -> tuple[float, float]:
    """Latitude and longitude in degrees of the RD coordinates `x`, `y` in metres."""
    dx, dy = (x - ORIGIN_X) * 1e-5, (y - ORIGIN_Y) * 1e-5
    lat = ORIGIN_LAT + sum(k * dx**p * dy**q for (p, q), k in _LAT.items()) / 3600
    lon = ORIGIN_LON + sum(k * dx**p * dy**q for (p, q), k in _LON.items()) / 3600
    return lat, lon


def from_wgs84(latitude: float, longitude: float) -> tuple[float, float]:
    """RD coordinates in metres of a WGS84 position (Newton iteration)."""
    x = ORIGIN_X + (longitude - ORIGIN_LON) * 66_000.0
    y = ORIGIN_Y + (latitude - ORIGIN_LAT) * 111_200.0
    for _ in range(8):
        lat, lon = to_wgs84(x, y)
        e_lat, e_lon = latitude - lat, longitude - lon
        if abs(e_lat) < 1e-10 and abs(e_lon) < 1e-10:
            break
        h = 1.0
        lat_x, lon_x = to_wgs84(x + h, y)
        lat_y, lon_y = to_wgs84(x, y + h)
        a, b = (lat_x - lat) / h, (lat_y - lat) / h
        c, d = (lon_x - lon) / h, (lon_y - lon) / h
        det = a * d - b * c
        x += (e_lat * d - b * e_lon) / det
        y += (a * e_lon - e_lat * c) / det
    return x, y
