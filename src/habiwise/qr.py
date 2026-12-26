"""A small QR code encoder for the address a phone should open.

Byte mode, error correction level M, versions 1 to 6 (up to 106 bytes). It exists
so that the pairing screen can show a scannable address without a dependency.
The result is a square of booleans, drawn as SVG by `svg`.
"""

type Matrix = list[list[bool]]

# Level M: (error-correction codewords per block, ((blocks, data codewords per block),)).
_BLOCKS = {
    1: (10, ((1, 16),)),
    2: (16, ((1, 28),)),
    3: (26, ((1, 44),)),
    4: (18, ((2, 32),)),
    5: (24, ((2, 43),)),
    6: (16, ((4, 27),)),
}
_ALIGNMENT = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34)}
MAX_BYTES = 106


class TooLong(ValueError):
    pass


def encode(text: str) -> Matrix:
    data = text.encode("utf-8")
    version = next(
        (
            v
            for v, (_, groups) in _BLOCKS.items()
            if len(data) <= sum(n * d for n, d in groups) - 2
        ),
        None,
    )
    if version is None:
        raise TooLong
    codewords = _interleave(_pad(data, version), version)
    size = 17 + 4 * version
    best: Matrix | None = None
    best_score = -1
    for mask in range(8):
        grid, reserved = _blank(version)
        _place(grid, reserved, codewords)
        _apply_mask(grid, reserved, mask)
        _format(grid, mask)
        score = _penalty(grid)
        if best is None or score < best_score:
            best, best_score = grid, score
    assert best is not None and len(best) == size
    return best


def svg(matrix: Matrix, quiet: int = 4) -> str:
    size = len(matrix) + 2 * quiet
    cells = "".join(
        f"M{x + quiet} {y + quiet}h1v1h-1z"
        for y, row in enumerate(matrix)
        for x, dark in enumerate(row)
        if dark
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        'shape-rendering="crispEdges" role="img" aria-label="QR">'
        f'<rect width="{size}" height="{size}" fill="#fff"/>'
        f'<path d="{cells}" fill="#000"/></svg>'
    )


def _pad(data: bytes, version: int) -> list[int]:
    capacity = sum(n * d for n, d in _BLOCKS[version][1])
    bits = "0100" + format(len(data), "08b") + "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, capacity * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    used = len(words)
    while len(words) < capacity:
        words.append((0xEC, 0x11)[(len(words) - used) % 2])
    return words


def _interleave(words: list[int], version: int) -> list[int]:
    ec_count, groups = _BLOCKS[version]
    blocks: list[list[int]] = []
    at = 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[at : at + size])
            at += size
    parity = [_remainder(block, ec_count) for block in blocks]
    out: list[int] = []
    for i in range(max(len(b) for b in blocks)):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec_count):
        out += [p[i] for p in parity]
    return out


def _multiply(x: int, y: int) -> int:
    result = 0
    for bit in range(7, -1, -1):
        result = (result << 1) ^ ((result >> 7) * 0x11D)
        result ^= ((y >> bit) & 1) * x
    return result


def _remainder(data: list[int], degree: int) -> list[int]:
    generator = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            generator[j] = _multiply(generator[j], root)
            if j + 1 < degree:
                generator[j] ^= generator[j + 1]
        root = _multiply(root, 2)
    result = [0] * degree
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        for i, coefficient in enumerate(generator):
            result[i] ^= _multiply(coefficient, factor)
    return result


def _blank(version: int) -> tuple[Matrix, list[list[bool]]]:
    size = 17 + 4 * version
    grid = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def put(x: int, y: int, dark: bool) -> None:
        if 0 <= x < size and 0 <= y < size:
            grid[y][x] = dark
            reserved[y][x] = True

    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                distance = max(abs(dx), abs(dy))
                put(cx + dx, cy + dy, distance not in (2, 4))
    for i in range(8, size - 8):
        put(i, 6, i % 2 == 0)
        put(6, i, i % 2 == 0)
    positions = _ALIGNMENT[version]
    for cy in positions:
        for cx in positions:
            if (cx, cy) in ((6, 6), (6, positions[-1]), (positions[-1], 6)):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    put(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
    for i in range(9):  # format areas, filled later
        for x, y in ((8, i), (i, 8)):
            reserved[y][x] = True
    for i in range(8):
        reserved[size - 1 - i][8] = True
        reserved[8][size - 1 - i] = True
    put(8, size - 8, True)  # the always-dark module
    return grid, reserved


def _place(grid: Matrix, reserved: list[list[bool]], words: list[int]) -> None:
    size = len(grid)
    bits = [(word >> (7 - i)) & 1 for word in words for i in range(8)]
    at = 0
    x = size - 1
    upward = True
    while x > 0:
        if x == 6:
            x -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for y in rows:
            for column in (x, x - 1):
                if not reserved[y][column]:
                    grid[y][column] = bool(bits[at]) if at < len(bits) else False
                    at += 1
        upward = not upward
        x -= 2


_MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def _apply_mask(grid: Matrix, reserved: list[list[bool]], mask: int) -> None:
    for y, row in enumerate(grid):
        for x in range(len(row)):
            if not reserved[y][x] and _MASKS[mask](x, y):
                row[x] = not row[x]


def _format(grid: Matrix, mask: int) -> None:
    size = len(grid)
    data = (0b00 << 3) | mask  # error correction level M is 00
    remainder = data
    for _ in range(10):
        remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
    bits = ((data << 10) | remainder) ^ 0x5412

    def bit(i: int) -> bool:
        return bool((bits >> i) & 1)

    for i in range(6):
        grid[i][8] = bit(i)
    grid[7][8], grid[8][8], grid[8][7] = bit(6), bit(7), bit(8)
    for i in range(9, 15):
        grid[8][14 - i] = bit(i)
    for i in range(8):
        grid[8][size - 1 - i] = bit(i)
    for i in range(8, 15):
        grid[size - 15 + i][8] = bit(i)
    grid[size - 8][8] = True


def _penalty(grid: Matrix) -> int:
    size = len(grid)
    score = 0
    for lines in (grid, [list(column) for column in zip(*grid, strict=True)]):
        for line in lines:
            run = 1
            for a, b in zip(line, line[1:], strict=False):
                run = run + 1 if a == b else 1
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
    for y in range(size - 1):
        for x in range(size - 1):
            if grid[y][x] == grid[y][x + 1] == grid[y + 1][x] == grid[y + 1][x + 1]:
                score += 3
    return score
