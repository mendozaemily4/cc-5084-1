"""Deterministic integer-image builders for the acceptance catalog.

The hand cases are tiny arrays whose prediction/residual stages are derived
by hand and transcribed as golden tables in :mod:`acceptance.catalog`.
The boundary builders are deterministic constructions with named landmarks
(no opaque random pixels in the headline cases); a seeded LCG is used only
for the broad matrix coverage.

All builders return plain flat sample lists in *pixel-interleaved* order
unless a layout conversion helper is used. They never import ``intimg``.
"""

from __future__ import annotations

import random
from dataclasses import dataclass


# --------------------------------------------------------------------------- #
# Hand-derived headline images (values are the manual oracle)
# --------------------------------------------------------------------------- #

def hand_wrap_image() -> dict:
    """W=4 H=3 C=1 B=8: row-tail extreme <-> next-row-head opposite extreme.

    Row 0 tail (3,0)=255 and row 1 head (0,1)=0 are adjacent in the coding
    symbol stream; row 1 tail (3,1)=0 and row 2 head (0,2)=255 likewise.
    With block_rows=1 every row is an independent restart with its own seed,
    so those cross-row wrap pairs never become prediction residuals.
    """
    w, h, c, b = 4, 3, 1, 8
    samples = [
        0, 10, 128, 255,   # y=0
        0, 200, 1, 0,      # y=1  (head 0 vs previous tail 255)
        255, 0, 64, 64,    # y=2  (head 255 vs previous tail 0)
    ]
    return {"width": w, "height": h, "channels": c, "bits": b,
            "layout": 0, "samples": samples}


def hand_black_image() -> dict:
    """W=2 H=2 C=1 B=1 all-zero: pixel hash collides with any zero stream."""
    return {"width": 2, "height": 2, "channels": 1, "bits": 1,
            "layout": 0, "samples": [0, 0, 0, 0]}


def hand_interleaved16_image() -> dict:
    """W=3 H=2 C=3 B=16 pixel-interleaved, per-channel hand tables.

    Flat order is R0 G0 B0 R1 G1 B1 ...; channel-specific ramps and explicit
    0 / 65535 neighbors make channel-stride swaps and 16-bit diff overflow
    visible at the stage level.
    """
    w, h, c, b = 3, 2, 3, 16
    # rows[y][channel][x]
    rows = [
        {0: [0, 32768, 65535], 1: [65535, 0, 1], 2: [1234, 5678, 65535]},
        {0: [65535, 0, 1000], 1: [1, 65535, 32768], 2: [0, 65535, 42]},
    ]
    samples: list[int] = []
    for y in range(h):
        for x in range(w):
            for ch in range(c):
                samples.append(rows[y][ch][x])
    return {"width": w, "height": h, "channels": c, "bits": b,
            "layout": 0, "samples": samples}


def hand_extreme_pairs(bits: int = 8) -> dict:
    """W=2 H=2 C=1 with explicit 0 / max pairs in both axes."""
    m = (1 << bits) - 1
    return {"width": 2, "height": 2, "channels": 1, "bits": bits,
            "layout": 0, "samples": [0, m, m, 0]}


# --------------------------------------------------------------------------- #
# Large boundary sample (GUI-safe B=16) and B=64 companion
# --------------------------------------------------------------------------- #

def boundary_large_16() -> dict:
    """192x96x3 @16bit structured boundary sample with named landmarks.

    Construction (documented so every pixel is reproducible by hand):
      c0: horizontal full ramp x*65535/(W-1) on every row, so each row tail
          is exactly 65535 and each next-row head exactly 0 (wrap pairs at
          every row boundary); plus explicit min/max adjacent landmarks.
      c1: vertical ramp y*65535/(H-1) plus a small deterministic phase.
      c2: multiplicative 16-bit mix (dense residuals) plus corner landmarks.
    """
    w, h, c, b = 192, 96, 3, 16
    m = (1 << b) - 1
    samples = [0] * (w * h * c)

    def idx(x: int, y: int, ch: int) -> int:
        return (y * w + x) * c + ch

    for y in range(h):
        for x in range(w):
            samples[idx(x, y, 0)] = (x * m) // (w - 1)
            samples[idx(x, y, 1)] = ((y * m) // (h - 1) + (x * 7919) % 257) % (m + 1)
            samples[idx(x, y, 2)] = ((x * 3 + y * 5 + 17) * 2654435761) & m
    # Explicit landmarks (also listed in catalog.CASES as expected values).
    landmarks = [
        (0, 0, 2, 0),
        (w - 1, h - 1, 2, m),
        (10, 10, 0, 0),
        (11, 10, 0, m),
        (10, 11, 0, m),
        (10, 12, 0, 0),
        (0, 47, 1, 0),
        (w - 1, 47, 1, m),
    ]
    for x, y, ch, v in landmarks:
        samples[idx(x, y, ch)] = v
    return {"width": w, "height": h, "channels": c, "bits": b,
            "layout": 0, "samples": samples, "landmarks": landmarks}


def boundary_b64() -> dict:
    """48x16x1 @64bit with explicit 0 / 2^64-1 adjacency and an LCG field."""
    w, h, c, b = 48, 16, 1, 64
    m = (1 << b) - 1
    rng = random.Random(20261202)  # deterministic LCG-style field
    samples = [rng.getrandbits(b) for _ in range(w * h)]
    # Force boundary landmarks at known positions.
    samples[0] = 0
    samples[1] = m
    samples[w] = m
    samples[w + 1] = 0
    samples[w * (h - 1) + (w - 1)] = m
    samples[w * (h - 1)] = 0
    return {"width": w, "height": h, "channels": c, "bits": b,
            "layout": 0, "samples": samples}


def boundary_chan4_b12() -> dict:
    """48x32x4 @12bit per-channel functions (channel-interleave coverage)."""
    w, h, c, b = 48, 32, 4, 12
    m = (1 << b) - 1
    samples = [0] * (w * h * c)
    for y in range(h):
        for x in range(w):
            samples[(y * w + x) * c + 0] = (x * m) // (w - 1)
            samples[(y * w + x) * c + 1] = (y * m) // (h - 1)
            samples[(y * w + x) * c + 2] = ((x * 5 + y * 11) * m) // (5 * w + 11 * h - 16)
            samples[(y * w + x) * c + 3] = ((x ^ y) * (m // 2 + 1)) % (m + 1)
    return {"width": w, "height": h, "channels": c, "bits": b,
            "layout": 0, "samples": samples}


# --------------------------------------------------------------------------- #
# Matrix builders (tiny, fast, broad)
# --------------------------------------------------------------------------- #

@dataclass
class MatrixSpec:
    width: int
    height: int
    channels: int
    bits: int
    layout: int
    kind: str
    seed: int = 1


def build_matrix_image(spec: MatrixSpec) -> dict:
    w, h, c, b = spec.width, spec.height, spec.channels, spec.bits
    m = (1 << b) - 1
    n = w * h * c
    if spec.kind == "checker_extremes":
        samples = []
        for i in range(n):
            samples.append(m if (i & 1) else 0)
    elif spec.kind == "ramp":
        samples = []
        for y in range(h):
            for x in range(w):
                for ch in range(c):
                    samples.append(((x * m) // max(1, w - 1) + y * 7 + ch * 13) % (m + 1))
    elif spec.kind == "lcg":
        rng = random.Random(spec.seed * 100003 + b * 31 + c)
        samples = [rng.randrange(1 << b) for _ in range(n)]
    else:
        raise ValueError(spec.kind)
    if spec.layout == 1:
        plane = [0] * n
        for y in range(h):
            for x in range(w):
                for ch in range(c):
                    plane[ch * w * h + y * w + x] = samples[(y * w + x) * c + ch]
        samples = plane
    return {"width": w, "height": h, "channels": c, "bits": b,
            "layout": spec.layout, "samples": samples}


def canonical_raw_bytes(img: dict) -> bytes:
    """Canonical LE per-sample serialization in the image's flat order."""
    sb = (img["bits"] + 7) // 8
    return b"".join(int(v).to_bytes(sb, "little") for v in img["samples"])


def pixel_fingerprint(img: dict) -> dict:
    """Two cheap pixel fingerprints; intentionally hash-only (collision prone)."""
    import hashlib
    raw = canonical_raw_bytes(img)
    return {
        "sha256_canonical_raw": hashlib.sha256(raw).hexdigest(),
        "sha256_samples_joined": hashlib.sha256(
            ",".join(str(v) for v in img["samples"]).encode()).hexdigest(),
        "additive_sum": sum(img["samples"]) & 0xFFFFFFFFFFFFFFFF,
        "raw_bytes": len(raw),
    }
