"""The QR encoder's structure; decoding was checked once with OpenCV (see the changelog)."""

import pytest

from habiwise import qr


@pytest.mark.parametrize(
    ("length", "size"), [(10, 21), (26, 25), (42, 29), (62, 33), (84, 37), (106, 41)]
)
def test_the_smallest_version_that_fits_is_used(length: int, size: int) -> None:
    assert len(qr.encode("a" * length)) == size


def test_finder_patterns_timing_and_dark_module_are_in_place() -> None:
    grid = qr.encode("http://192.168.1.5:8780/")
    size = len(grid)
    for x, y in ((0, 0), (size - 7, 0), (0, size - 7)):
        assert all(grid[y][x + i] and grid[y + 6][x + i] for i in range(7))
        assert all(grid[y + i][x] and grid[y + i][x + 6] for i in range(7))
        assert grid[y + 3][x + 3] and not grid[y + 1][x + 1]
    assert all(grid[6][i] == (i % 2 == 0) for i in range(8, size - 8))
    assert grid[size - 8][8]


def test_the_same_text_gives_the_same_picture_and_too_long_is_refused() -> None:
    assert qr.encode("x") == qr.encode("x")
    with pytest.raises(qr.TooLong):
        qr.encode("a" * (qr.MAX_BYTES + 1))
    assert qr.svg(qr.encode("x")).startswith("<svg")
