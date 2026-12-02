"""Image model and enumerations shared by the codec, IO and UI layers."""

from __future__ import annotations

from dataclasses import dataclass, field

FORMAT_VERSION = 1
MAGIC = b"IIC1"

#: Sample order inside the flat ``Image.samples`` array.
LAYOUT_PIXEL = 0  # pixel-interleaved: index = ((y * W + x) * C) + c
LAYOUT_PLANE = 1  # channel planes:      index = (c * H + y) * W + x

LAYOUT_NAMES = {
    LAYOUT_PIXEL: "pixel-interleaved (RGBx)",
    LAYOUT_PLANE: "planar (channel planes)",
}
LAYOUT_BY_NAME = {
    "pixel": LAYOUT_PIXEL,
    "interleaved": LAYOUT_PIXEL,
    "pixel-interleaved": LAYOUT_PIXEL,
    "plane": LAYOUT_PLANE,
    "planar": LAYOUT_PLANE,
}

#: Neighborhood predictor modes recorded in the stream header.
PRED_NONE = 0   # no prediction; residual is the sample itself
PRED_LEFT = 1   # left same-channel neighbor, row-start fallback to top/seed
PRED_TOP = 2    # top same-channel neighbor, block-first-row fallback to left/seed
PRED_PAETH = 3  # PNG Paeth(left, top, top-left), boundary fallback to left
PRED_AVG = 4    # floor((left + top) / 2) over available neighbors

PREDICTOR_NAMES = {
    PRED_NONE: "none",
    PRED_LEFT: "left",
    PRED_TOP: "top",
    PRED_PAETH: "paeth",
    PRED_AVG: "avg",
}
PREDICTOR_BY_NAME = {name: value for value, name in PREDICTOR_NAMES.items()}
PREDICTOR_LABELS = {
    PRED_NONE: "无预测 (raw residual)",
    PRED_LEFT: "左邻预测 (left)",
    PRED_TOP: "上邻预测 (top)",
    PRED_PAETH: "Paeth 邻域预测",
    PRED_AVG: "邻域均值 (avg)",
}

#: Entropy path.
ENT_GR = 0    # per-block parameter Golomb-Rice + bijective residual map
ENT_RAW = 1   # fixed (bits+1)-bit mapped residuals, no entropy compression

ENTROPY_NAMES = {ENT_GR: "golomb-rice", ENT_RAW: "fixed-width"}
ENTROPY_BY_NAME = {name: value for value, name in ENTROPY_NAMES.items()}
ENTROPY_ALIASES = {
    "gr": ENT_GR,
    "golomb-rice": ENT_GR,
    "golomb": ENT_GR,
    "golombrice": ENT_GR,
    "rice": ENT_GR,
    "raw": ENT_RAW,
    "fixed-width": ENT_RAW,
    "fixed": ENT_RAW,
    "fixedwidth": ENT_RAW,
}

#: Sanity bounds so a malformed header cannot request absurd allocation.
MAX_DIMENSION = 100_000
MAX_CHANNELS = 64
MAX_BITS = 64
MAX_SAMPLES = 50_000_000
MAX_BLOCK_ROWS = 65_535


@dataclass
class Image:
    """An integer image in coding order.

    ``samples`` has exactly ``width * height * channels`` entries. Its order
    follows ``layout``; use :meth:`index` / :meth:`get` for coordinate access.
    """

    width: int
    height: int
    channels: int
    bits: int
    layout: int = LAYOUT_PIXEL
    samples: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        validate_spec(self.width, self.height, self.channels, self.bits)
        expected = self.width * self.height * self.channels
        if self.samples is None:
            self.samples = []
        if len(self.samples) != expected:
            raise ValueError(
                f"sample count {len(self.samples)} != "
                f"W*H*C={self.width * self.height * self.channels}"
            )

    @property
    def max_value(self) -> int:
        return (1 << self.bits) - 1

    @property
    def sample_bytes(self) -> int:
        """Bytes used per sample by the canonical little-endian raw encoding."""
        return (self.bits + 7) // 8

    def index(self, x: int, y: int, c: int) -> int:
        w, h, ch = self.width, self.height, self.channels
        if not (0 <= x < w and 0 <= y < h and 0 <= c < ch):
            raise IndexError(f"coordinate out of range: ({x},{y},{c})")
        if self.layout == LAYOUT_PIXEL:
            return (y * w + x) * ch + c
        return c * w * h + y * w + x

    def get(self, x: int, y: int, c: int) -> int:
        return self.samples[self.index(x, y, c)]

    def set(self, x: int, y: int, c: int, value: int) -> None:
        self.samples[self.index(x, y, c)] = value

    def validate_values(self) -> None:
        top = 1 << self.bits
        for i, v in enumerate(self.samples):
            if not isinstance(v, int) or isinstance(v, bool) or v < 0 or v >= top:
                raise ValueError(
                    f"sample at flat index {i} is {v!r}, outside "
                    f"[0, {top - 1}] for {self.bits}-bit samples"
                )


def validate_spec(width: int, height: int, channels: int, bits: int) -> None:
    """Validate the explicit image specification.

    ``width == height == 0`` is the defined empty image. Exactly one of them
    being zero, or any non-positive channel/bit count, is an error.
    """
    from .errors import SpecError

    if not all(isinstance(v, int) and not isinstance(v, bool) for v in
               (width, height, channels, bits)):
        raise SpecError("width/height/channels/bits must be integers")
    if width < 0 or height < 0:
        raise SpecError("width and height must be non-negative")
    if width == 0 or height == 0:
        if not (width == 0 and height == 0):
            raise SpecError(
                "empty image must have width=height=0; a zero dimension with a "
                "positive other dimension is not supported"
            )
        # Defined empty image: no samples, but channels/bits still describe the
        # intended sample format so the stream is self-describing.
        if channels < 1 or channels > MAX_CHANNELS:
            raise SpecError(f"channels must be in 1..{MAX_CHANNELS}, got {channels}")
        if bits < 1 or bits > MAX_BITS:
            raise SpecError(f"sample bit width must be in 1..{MAX_BITS}, got {bits}")
        return
    if width > MAX_DIMENSION or height > MAX_DIMENSION:
        raise SpecError(f"dimension exceeds limit {MAX_DIMENSION}")
    if channels < 1 or channels > MAX_CHANNELS:
        raise SpecError(f"channels must be in 1..{MAX_CHANNELS}, got {channels}")
    if bits < 1 or bits > MAX_BITS:
        raise SpecError(f"sample bit width must be in 1..{MAX_BITS}, got {bits}")
    total = width * height * channels
    if total > MAX_SAMPLES:
        raise SpecError(f"sample count {total} exceeds limit {MAX_SAMPLES}")


def is_empty(image: Image) -> bool:
    return image.width == 0 and image.height == 0
