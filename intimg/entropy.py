"""Bijective signed-residual mapping and Golomb-Rice entropy coding.

The mapping is the arbitrary-precision zigzag transform

    u = 2*d      if d >= 0
    u = -2*d - 1 if d < 0

which is a bijection on all Python integers (no fixed-width shift pitfalls, so
the adjacent 0 / 2**B-1 worst case is safe for any supported B).

Golomb-Rice with parameter ``k`` encodes ``u = (q << k) | r`` where ``q`` is
written in unary (``q`` zero bits then a one) and ``r`` in ``k`` plain bits.
The encoder chooses the cheapest fixed ``k`` per independently coded block and
stores it in the block header; the decoder needs no tables or side state beyond
that byte, which keeps block decoding independent.
"""

from __future__ import annotations

from .bitio import BitReader, BitWriter


def map_residual(d: int) -> int:
    return 2 * d if d >= 0 else -2 * d - 1


def unmap_residual(u: int) -> int:
    if u < 0:
        raise ValueError("mapped residual must be non-negative")
    if u & 1:
        return -((u >> 1) + 1)
    return u >> 1


def golomb_bits(u: int, k: int) -> int:
    """Exact bit cost of encoding ``u`` with Golomb-Rice parameter ``k``."""
    q = u >> k
    return q + 1 + k


def choose_k(values: list[int], max_k: int = 65) -> int:
    """Pick the ``k`` minimizing total encoded bits for this block.

    Ties are resolved toward the smaller ``k`` (shorter remainder fields and
    simpler decoder work).
    """
    if not values:
        return 0
    upper = min(max_k, max(1, max(values).bit_length()))
    best_k = 0
    best_cost: int | None = None
    for k in range(upper + 1):
        cost = 0
        for u in values:
            cost += golomb_bits(u, k)
        if best_cost is None or cost < best_cost:
            best_cost = cost
            best_k = k
    return best_k


def encode_golomb_rice(writer: BitWriter, values: list[int], k: int) -> None:
    mask = (1 << k) - 1 if k else 0
    for u in values:
        q = u >> k
        writer.write_unary(q)
        if k:
            writer.write_bits(u & mask, k)


def decode_golomb_rice(reader: BitReader, count: int, k: int) -> list[int]:
    mask = (1 << k) - 1 if k else 0
    out = [0] * count
    for i in range(count):
        q = reader.read_unary()
        r = reader.read_bits(k) if k else 0
        out[i] = (q << k) | (r & mask)
    return out


def encode_fixed(writer: BitWriter, values: list[int], width: int) -> None:
    for u in values:
        writer.write_bits(u, width)


def decode_fixed(reader: BitReader, count: int, width: int) -> list[int]:
    return [reader.read_bits(width) for _ in range(count)]
