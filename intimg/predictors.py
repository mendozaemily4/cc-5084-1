"""Neighborhood prediction with explicit row/block boundary rules.

All differences and predictor sums use Python arbitrary-precision integers, so
adjacent samples 0 and ``2**B - 1`` (the worst case for every supported bit
width up to 64) can never overflow a fixed-width accumulator.

Block decision (see docs/FORMAT.md): the stream is split into row bands of
``block_rows`` rows. Each band is an independently decodable block. The encoder
stores the C anchor samples at ``(x=0, y=y0)`` (one per channel) raw in the
block header; prediction restarts at every block. Inside a block, row starts
fall back to the top neighbor (or the anchor seed at the block's first row).
"""

from __future__ import annotations

from typing import Iterator

from .model import (
    LAYOUT_PIXEL,
    PRED_AVG,
    PRED_LEFT,
    PRED_NONE,
    PRED_PAETH,
    PRED_TOP,
    Image,
)


def paeth(a: int, b: int, c: int) -> int:
    """PNG Paeth predictor: a=left, b=top, c=top-left."""
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def iter_block_coords(
    width: int,
    height: int,
    channels: int,
    layout: int,
    y0: int,
    row_count: int,
) -> Iterator[tuple[int, int, int]]:
    """Yield ``(x, y, c)`` in the exact coding order of a block band."""
    y1 = y0 + row_count
    if layout == LAYOUT_PIXEL:
        for y in range(y0, y1):
            for x in range(width):
                for c in range(channels):
                    yield x, y, c
    else:  # planar: whole channel planes, band rows inside each plane
        for c in range(channels):
            for y in range(y0, y1):
                for x in range(width):
                    yield x, y, c


def predict_at(
    samples: list[int],
    image: Image,
    x: int,
    y: int,
    c: int,
    y0: int,
    mode: int,
    seed: int,
) -> int:
    """Return the predictor for one logical sample.

    ``samples`` is the flat coding-order array. During decoding it already
    contains reconstructed neighbors; during encoding it contains originals.
    """
    w = image.width
    ch = image.channels
    layout = image.layout

    if y == y0 and x == 0:
        # Block anchor: the raw seed stored in the block header.
        return seed

    if layout == LAYOUT_PIXEL:
        row_base = (y * w + x) * ch
        idx_self = row_base + c
        idx_left = idx_self - ch if x > 0 else None
        idx_top = idx_self - w * ch if y > y0 else None
        idx_tl = idx_self - w * ch - ch if (x > 0 and y > y0) else None
    else:
        plane_base = c * w * image.height
        idx_self = plane_base + y * w + x
        idx_left = idx_self - 1 if x > 0 else None
        idx_top = idx_self - w if y > y0 else None
        idx_tl = idx_self - w - 1 if (x > 0 and y > y0) else None

    left = samples[idx_left] if idx_left is not None else None
    top = samples[idx_top] if idx_top is not None else None
    tl = samples[idx_tl] if idx_tl is not None else None

    if mode == PRED_NONE:
        return 0
    if mode == PRED_LEFT:
        if left is not None:
            return left
        if top is not None:
            return top
        return seed
    if mode == PRED_TOP:
        if top is not None:
            return top
        if left is not None:
            return left
        return seed
    if mode == PRED_AVG:
        if left is not None and top is not None:
            return (left + top) // 2
        if left is not None:
            return left
        if top is not None:
            return top
        return seed
    if mode == PRED_PAETH:
        if left is not None and top is not None and tl is not None:
            return paeth(left, top, tl)
        # At a grid boundary Paeth's three neighbors are not all available;
        # use the same directional fallback as PRED_LEFT.
        if left is not None:
            return left
        if top is not None:
            return top
        return seed
    raise ValueError(f"unknown predictor mode {mode}")


def residual_range(bits: int) -> tuple[int, int]:
    """Inclusive range of a prediction residual for B-bit unsigned samples."""
    m = (1 << bits) - 1
    return -m, m
