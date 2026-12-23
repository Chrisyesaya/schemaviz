"""Independent, reproducible random streams.

Each (seed, scope...) pair gets its own stream, so adding a table or a column does
not reshuffle the values of unrelated ones.
"""

from __future__ import annotations

import hashlib
import random


def derive(seed: int, *scope: object) -> int:
    """Derive a 64-bit integer from a seed and a scope. Stable across platforms."""
    text = "\x1f".join([str(seed), *(str(part) for part in scope)])
    return int.from_bytes(hashlib.blake2b(text.encode(), digest_size=8).digest(), "big")


def stream(seed: int, *scope: object) -> random.Random:
    return random.Random(derive(seed, *scope))


class Permutation:
    """A seeded bijection over ``range(size)`` using O(1) memory.

    A small Feistel network covers the next even power of two and walks the cycle
    until the result lands inside the range. This is how unique combinations are
    drawn without keeping a retry loop alive.
    """

    def __init__(self, size: int, key: int) -> None:
        if size < 1:
            raise ValueError("size must be positive")
        self.size = size
        self._half = max(1, (max(size - 1, 1).bit_length() + 1) // 2)
        self._mask = (1 << self._half) - 1
        mixer = random.Random(key)
        self._keys = [mixer.getrandbits(64) | 1 for _ in range(4)]

    def __getitem__(self, index: int) -> int:
        if not 0 <= index < self.size:
            raise IndexError(index)
        value = index
        while True:
            left, right = value >> self._half, value & self._mask
            for key in self._keys:
                mixed = ((right + 1) * key) & 0xFFFFFFFFFFFFFFFF
                left, right = right, left ^ ((mixed >> 29) & self._mask)
            value = (left << self._half) | right
            if value < self.size:
                return value
