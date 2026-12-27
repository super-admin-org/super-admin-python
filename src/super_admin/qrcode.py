"""QR codes of ISO/IEC 18004 in byte mode, with error correction level M. A port of the PHP edition's encoder, so that
no other package is needed and no outside service sees the secret in the code."""

from __future__ import annotations

import re

from markupsafe import Markup

# The error correction codewords per block and the number of blocks of level M, by version.
_ECC = (
    0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26,
    26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28,
)
_BLOCKS = (
    0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16,
    17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49,
)
_MASKS = (
    lambda x, y: (x + y) % 2, lambda x, y: y % 2, lambda x, y: x % 3, lambda x, y: (x + y) % 3, lambda x, y: (x // 3 + y // 2) % 2,
    lambda x, y: x * y % 2 + x * y % 3, lambda x, y: (x * y % 2 + x * y % 3) % 2, lambda x, y: ((x + y) % 2 + x * y % 3) % 2,
)
"""A mask inverts the modules for which it gives 0."""


def svg(text: str) -> Markup:
    """The code as an image of about 200 pixels, with a margin of 4 modules. Each module is a whole number of pixels."""
    rows = matrix(text)
    box = len(rows) + 8
    pixels = box * max(2, 200 // box)
    path = "".join(f"M{x + 4},{y + 4}h1v1h-1z" for y, row in enumerate(rows) for x, dark in enumerate(row) if dark)
    return Markup(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {box} {box}" width="{pixels}" height="{pixels}" '
        f'shape-rendering="crispEdges" role="img" aria-label="QR code"><rect width="100%" height="100%" fill="#ffffff"/>'
        f'<path d="{path}" fill="#000000"/></svg>'
    )


def matrix(text: str) -> list[list[bool]]:
    """The dark modules, by row and column."""
    data = text.encode()
    for version in range(1, 41):
        if 4 + _length_bits(version) + 8 * len(data) <= 8 * _capacity(version):
            return _Code(version, data).dark
    raise ValueError("The text is too long for a QR code.")


def _length_bits(version: int) -> int:
    return 8 if version < 10 else 16


def _modules(version: int) -> int:
    """How many modules hold data or error correction."""
    modules = (16 * version + 128) * version + 64
    if version >= 2:
        alignments = version // 7 + 2
        modules -= (25 * alignments - 10) * alignments - 55
    return modules - 36 if version >= 7 else modules


def _capacity(version: int) -> int:
    return _modules(version) // 8 - _ECC[version] * _BLOCKS[version]


def _multiply(x: int, y: int) -> int:
    """In the field GF(2^8) with the polynomial 0x11d."""
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= (y >> i & 1) * x
    return z


def _divisor(degree: int) -> list[int]:
    result, root = [0] * (degree - 1) + [1], 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _multiply(result[j], root) ^ (result[j + 1] if j + 1 < degree else 0)
        root = _multiply(root, 2)
    return result


def _remainder(data: bytes, divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for byte in data:
        factor = byte ^ result[0]
        result = [old ^ _multiply(one, factor) for old, one in zip([*result[1:], 0], divisor)]
    return result


class _Code:
    def __init__(self, version: int, data: bytes) -> None:
        self.version, self.size = version, 4 * version + 17
        self.dark = [[False] * self.size for _ in range(self.size)]
        # A fixed module belongs to a pattern, so it holds no data and no mask changes it.
        self.fixed = [[False] * self.size for _ in range(self.size)]
        self._patterns()
        self._fill(self._corrected(self._encode(data)))
        penalties = []
        for mask in range(8):
            self._mask(mask)
            self._format(mask)
            penalties.append(self._penalty())
            self._mask(mask)
        best = penalties.index(min(penalties))
        self._mask(best)
        self._format(best)

    def _encode(self, data: bytes) -> bytes:
        capacity, length = _capacity(self.version), _length_bits(self.version)
        bits = f"0100{len(data):0{length}b}" + "".join(f"{byte:08b}" for byte in data)
        bits += "0" * min(4, 8 * capacity - len(bits))
        bits += "0" * (-len(bits) % 8)
        words = bytes(int(bits[i : i + 8], 2) for i in range(0, len(bits), 8))
        return (words + b"\xec\x11" * capacity)[:capacity]

    def _corrected(self, data: bytes) -> bytes:
        """The data in blocks, each with its error correction, and the codewords of the blocks in turns."""
        blocks, per_block, total = _BLOCKS[self.version], _ECC[self.version], _modules(self.version) // 8
        short, size, divisor = blocks - total % blocks, total // blocks - per_block, _divisor(per_block)
        parts, start = [], 0
        for i in range(blocks):
            end = start + size + (i >= short)
            parts.append(data[start:end])
            start = end
        corrections = [_remainder(part, divisor) for part in parts]
        result = [part[i] for i in range(size + 1) for part in parts if i < len(part)]
        return bytes(result + [one[i] for i in range(per_block) for one in corrections])

    def _fix(self, x: int, y: int, dark: bool) -> None:
        self.dark[y][x], self.fixed[y][x] = dark, True

    def _patterns(self) -> None:
        for i in range(self.size):
            self._fix(6, i, i % 2 == 0)
            self._fix(i, 6, i % 2 == 0)
        for left, top in ((3, 3), (self.size - 4, 3), (3, self.size - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    if 0 <= left + dx < self.size and 0 <= top + dy < self.size:
                        self._fix(left + dx, top + dy, max(abs(dx), abs(dy)) not in (2, 4))
        places = self._alignments()
        corners = {(places[0], places[0]), (places[0], places[-1]), (places[-1], places[0])} if places else set()
        for x in places:
            for y in places:
                if (x, y) in corners:
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._fix(x + dx, y + dy, max(abs(dx), abs(dy)) != 1)
        self._format(0)
        self._version()

    def _alignments(self) -> list[int]:
        if self.version == 1:
            return []
        count = self.version // 7 + 2
        step = (self.version * 8 + count * 3 + 5) // (count * 4 - 4) * 2
        return [6, *(self.size - 7 - i * step for i in range(count - 2, -1, -1))]

    def _format(self, mask: int) -> None:
        rest = mask
        for _ in range(10):
            rest = (rest << 1) ^ ((rest >> 9) * 0x537)
        bits = (mask << 10 | rest) ^ 0x5412
        first = [(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)] + [(14 - i, 8) for i in range(9, 15)]
        second = [(self.size - 1 - i, 8) for i in range(8)] + [(8, self.size - 15 + i) for i in range(8, 15)]
        for places in (first, second):
            for i, (x, y) in enumerate(places):
                self._fix(x, y, bits >> i & 1 == 1)
        self._fix(8, self.size - 8, True)

    def _version(self) -> None:
        if self.version < 7:
            return
        rest = self.version
        for _ in range(12):
            rest = (rest << 1) ^ ((rest >> 11) * 0x1F25)
        bits = self.version << 12 | rest
        for i in range(18):
            a, b = self.size - 11 + i % 3, i // 3
            self._fix(a, b, bits >> i & 1 == 1)
            self._fix(b, a, bits >> i & 1 == 1)

    def _fill(self, words: bytes) -> None:
        """Fills the free modules in columns of two, from the right, going up and down in turns."""
        bits = iter("".join(f"{word:08b}" for word in words))
        for right in (*range(self.size - 1, 6, -2), 5, 3, 1):
            for step in range(self.size):
                y = step if (right + 1) & 2 else self.size - 1 - step
                for x in (right, right - 1):
                    if not self.fixed[y][x]:
                        self.dark[y][x] = next(bits, "0") == "1"

    def _mask(self, mask: int) -> None:
        """Applying a mask again undoes it."""
        for y, row in enumerate(self.dark):
            for x in range(self.size):
                if not self.fixed[y][x] and _MASKS[mask](x, y) == 0:
                    row[x] = not row[x]

    def _penalty(self) -> int:
        """How hard the code is to read, by the four rules of the standard."""
        rows = ["".join("1" if dark else "0" for dark in row) for row in self.dark]
        penalty = 0
        for line in (*rows, *map("".join, zip(*rows))):
            penalty += sum(len(run) - 2 for run in re.findall("0{5,}|1{5,}", line))
            penalty += 40 * len(re.findall("(?=10111010000|00001011101)", line))
        for above, below in zip(rows, rows[1:]):
            penalty += 3 * sum(above[x : x + 2] == below[x : x + 2] in ("00", "11") for x in range(self.size - 1))
        total = self.size**2
        uneven = abs(20 * sum(row.count("1") for row in rows) - 10 * total)
        return penalty + ((uneven + total - 1) // total - 1) * 10
