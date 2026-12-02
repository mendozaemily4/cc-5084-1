"""Raw integer image loading/dumping and deterministic test patterns.

Two raw container encodings are supported on input:

* ``packing="le"`` (default): every sample occupies ``ceil(bits/8)`` bytes in
  little-endian order. This covers 8/16/32/64-bit native raw dumps and also
  stores e.g. 10/12-bit samples in 2 bytes each (values must fit ``bits``).
* ``packing="bits"``: samples are packed back-to-back at exactly ``bits`` bits,
  most-significant-bit first (compact high-bit-depth raw streams).

The toolkit's own canonical raw output always uses the little-endian
per-sample encoding; the IIC1 content CRC is computed over that encoding.
"""

from __future__ import annotations

import random
from pathlib import Path

from .bitio import BitReader, BitWriter
from .errors import InputLengthError
from .model import LAYOUT_PIXEL, Image

PATTERN_NAMES = ("ramp", "extrema", "adjacent", "interleaved", "random")
PATTERN_LABELS = {
    "ramp": "线性斜坡 (full-range ramp)",
    "extrema": "孤立极值 (isolated 0 / max)",
    "adjacent": "最小-最大相邻 (0 与 2^B-1 adjacent)",
    "interleaved": "交错通道 (per-channel patterns)",
    "random": "确定性随机 (seeded random)",
}


def load_raw_file(
    path: str | Path,
    width: int,
    height: int,
    channels: int,
    bits: int,
    layout: int = LAYOUT_PIXEL,
    packing: str = "le",
) -> Image:
    data = Path(path).read_bytes()
    return load_raw_bytes(data, width, height, channels, bits, layout, packing)


def load_raw_bytes(
    data: bytes,
    width: int,
    height: int,
    channels: int,
    bits: int,
    layout: int = LAYOUT_PIXEL,
    packing: str = "le",
) -> Image:
    expected_n = width * height * channels
    if expected_n == 0:
        if data:
            raise InputLengthError(
                f"empty specification W=H=0 expects 0 raw bytes, file has {len(data)}"
            )
        return Image(width=width, height=height, channels=channels, bits=bits,
                     layout=layout, samples=[])

    top = 1 << bits
    if packing == "le":
        sb = (bits + 7) // 8
        expected_bytes = expected_n * sb
        if len(data) != expected_bytes:
            raise InputLengthError(
                f"raw length {len(data)} bytes does not match expected "
                f"{expected_bytes} (W={width}, H={height}, C={channels}, "
                f"B={bits}, {sb} bytes/sample, packing=le)"
            )
        samples = [0] * expected_n
        for i in range(expected_n):
            v = int.from_bytes(data[i * sb : (i + 1) * sb], "little", signed=False)
            if v >= top:
                raise InputLengthError(
                    f"sample #{i} value {v} does not fit in {bits} bits "
                    f"(max {top - 1}); check --bits/--packing"
                )
            samples[i] = v
    elif packing == "bits":
        expected_bytes = (expected_n * bits + 7) // 8
        if len(data) != expected_bytes:
            raise InputLengthError(
                f"packed raw length {len(data)} bytes does not match expected "
                f"{expected_bytes} ({expected_n} samples × {bits} bits)"
            )
        reader = BitReader(data)
        samples = [reader.read_bits(bits) for _ in range(expected_n)]
    else:
        raise ValueError(f"unknown packing {packing!r} (use 'le' or 'bits')")
    return Image(width=width, height=height, channels=channels, bits=bits,
                 layout=layout, samples=samples)


def dump_raw_file(image: Image, path: str | Path, packing: str = "le") -> int:
    data = dump_raw_bytes(image, packing)
    Path(path).write_bytes(data)
    return len(data)


def dump_raw_bytes(image: Image, packing: str = "le") -> bytes:
    image.validate_values()
    if packing == "le":
        sb = image.sample_bytes
        return b"".join(v.to_bytes(sb, "little") for v in image.samples)
    if packing == "bits":
        writer = BitWriter()
        for v in image.samples:
            writer.write_bits(v, image.bits)
        return writer.finish()
    raise ValueError(f"unknown packing {packing!r} (use 'le' or 'bits')")


# --------------------------------------------------------------------------- #
# Deterministic patterns (all built in pixel-interleaved coordinate order)
# --------------------------------------------------------------------------- #

def make_pattern(
    name: str,
    width: int,
    height: int,
    channels: int,
    bits: int,
    seed: int = 12345,
) -> Image:
    if width <= 0 or height <= 0 or channels <= 0 or not (1 <= bits <= 64):
        raise ValueError("pattern requires positive W,H,C and 1..64 bits")
    if name not in PATTERN_NAMES:
        raise ValueError(f"unknown pattern {name!r}; choose from {PATTERN_NAMES}")
    image = Image(width=width, height=height, channels=channels, bits=bits,
                  layout=LAYOUT_PIXEL, samples=[0] * (width * height * channels))
    m = (1 << bits) - 1

    def put(x: int, y: int, c: int, v: int) -> None:
        image.set(x, y, c, max(0, min(m, int(v))))

    if name == "ramp":
        # Full-range horizontal ramp, plus a gentle vertical/channel phase so
        # top/Paeth predictors have real structure.
        for y in range(height):
            for x in range(width):
                base = (x * m) // max(1, width - 1)
                for c in range(channels):
                    phase = (y * 7 + c * 13) % max(1, m + 1)
                    put(x, y, c, (base + phase) % (m + 1))
    elif name == "extrema":
        # Mid-gray field with isolated 0 and max pixels, including adjacent
        # min/max pairs that exercise the wide difference range.
        mid = m // 2
        for y in range(height):
            for x in range(width):
                for c in range(channels):
                    put(x, y, c, mid + ((x + y + c) & 1) * 3 - 1)
        spots = [
            (2 % width, 2 % height, 0, 0),
            ((3) % width, 2 % height, 0, m),
            (2 % width, (3) % height, 0, m),
            ((3) % width, (3) % height, 0, 0),
        ]
        for x, y, c, v in spots:
            if c < channels:
                put(x, y, c, v)
        for c in range(channels):
            put(0, 0, c, 0)
            put(width - 1, height - 1, c, m)
    elif name == "adjacent":
        # Every row alternates the two extremes; neighboring samples differ by
        # exactly 2^B-1 in both horizontal and vertical directions.
        for y in range(height):
            for x in range(width):
                extreme = m if ((x + y) & 1) else 0
                for c in range(channels):
                    put(x, y, c, extreme if c % 2 == 0 else (m ^ extreme) & m)
    elif name == "interleaved":
        # Distinct deterministic function per channel; channel interleaving
        # bugs would immediately swap channels in the round-trip comparison.
        for y in range(height):
            for x in range(width):
                put(x, y, 0, (x * m) // max(1, width - 1))
                if channels > 1:
                    put(x, y, 1, (y * m) // max(1, height - 1))
                if channels > 2:
                    put(x, y, 2, ((x * 3 + y * 5) * m) // max(1, 3 * width + 5 * height - 8))
                if channels > 3:
                    put(x, y, 3, ((x ^ y) * (m // 2 + 1)) % (m + 1))
                for c in range(4, channels):
                    put(x, y, c, ((x * (c + 1) + y * (c * 2 + 1)) * m)
                        // max(1, (c + 1) * width + (c * 2 + 1) * height - 1))
    elif name == "random":
        rng = random.Random(seed)
        for i in range(len(image.samples)):
            image.samples[i] = rng.randrange(1 << bits)
    image.validate_values()
    return image
