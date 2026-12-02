"""Independent decoding reference for the IIC1 acceptance suite.

This module is a *second implementation* of the IIC1 format written from
``docs/FORMAT.md`` for acceptance purposes. It deliberately shares no code
with :mod:`intimg`:

* CRC32 is a separate table-driven implementation (the main path uses
  :mod:`zlib`);
* bit access is a simple bit-at-a-time cursor with an explicit bit position
  (the main :class:`intimg.bitio.BitReader` uses an accumulator fill);
* container walking is one offset cursor recording every file offset;
* prediction is a streaming scanline with per-channel previous/current row
  buffers (the main predictor random-accesses a flat reconstructed array);
* the decoder exposes a full per-symbol stage trace (neighbors, predictor,
  mapped residual, signed residual, reconstructed sample, bit position)
  and can recover a single block by its embedded block index.

It is a concise oracle, not a production decoder: it uses straightforward
loops and only the Python standard library.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

# --------------------------------------------------------------------------- #
# Constants (copied from the format specification, not imported from intimg)
# --------------------------------------------------------------------------- #

MAGIC = b"IIC1"
HDR_TAG = b"HDR "
BLK_TAG = b"BLK "
TRL_TAG = b"TRL "

HDR_PAYLOAD_LEN = 32
HDR_FIELDS_LEN = 27
BLK_META_LEN = 11
TRL_PAYLOAD_LEN = 20
CHUNK_HEAD_LEN = 8
CHUNK_CRC_LEN = 4
MAX_CHUNK_PAYLOAD = 256 * 1024 * 1024
MAX_UNARY_RUN = 1 << 20

LAYOUT_PIXEL = 0
LAYOUT_PLANE = 1
PRED_NONE = 0
PRED_LEFT = 1
PRED_TOP = 2
PRED_PAETH = 3
PRED_AVG = 4
ENT_GR = 0
ENT_FIXED = 1

PRED_NAMES = {
    PRED_NONE: "none",
    PRED_LEFT: "left",
    PRED_TOP: "top",
    PRED_PAETH: "paeth",
    PRED_AVG: "avg",
}


# --------------------------------------------------------------------------- #
# Errors: every failure carries the stage and (when known) the file offset
# --------------------------------------------------------------------------- #

class RefError(Exception):
    """Base class for the independent reference decoder."""

    def __init__(
        self,
        message: str,
        *,
        stage: str | None = None,
        byte_offset: int | None = None,
        bit_offset: int | None = None,
        block_index: int | None = None,
        coord: tuple[int, int, int] | None = None,
    ) -> None:
        super().__init__(message)
        self.stage = stage
        self.byte_offset = byte_offset
        self.bit_offset = bit_offset
        self.block_index = block_index
        self.coord = coord

    def location(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "byte_offset": self.byte_offset,
            "bit_offset": self.bit_offset,
            "block_index": self.block_index,
            "coord": list(self.coord) if self.coord is not None else None,
            "error_type": type(self).__name__,
            "message": str(self),
        }


class RefTruncated(RefError):
    """The byte region ends before a declared field/code is complete."""


class RefFormat(RefError):
    """The stream violates the IIC1 structural/semantic grammar."""


class RefCrc(RefError):
    """A chunk CRC or the content CRC does not match."""


class RefRange(RefError):
    """A reconstructed sample leaves the declared bit-depth domain."""


class RefBlockRejected(RefError):
    """One independently recoverable block cannot be decoded."""


# --------------------------------------------------------------------------- #
# Independent CRC32-IEEE (same polynomial as zlib, own table/loop)
# --------------------------------------------------------------------------- #

def build_crc_table() -> list[int]:
    table: list[int] = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ 0xEDB88320 if crc & 1 else crc >> 1
        table.append(crc & 0xFFFFFFFF)
    return table


CRC_TABLE = build_crc_table()


def crc32_ieee(data: bytes | bytearray, crc: int = 0) -> int:
    """CRC32/ISO-HDLC (the IIC1 chunk/TRL polynomial), table-driven."""
    c = crc ^ 0xFFFFFFFF
    for b in data:
        c = CRC_TABLE[(c ^ b) & 0xFF] ^ (c >> 8)
    return c ^ 0xFFFFFFFF


# --------------------------------------------------------------------------- #
# Minimal big-endian field view + bit-at-a-time cursor
# --------------------------------------------------------------------------- #

class ByteView:
    """Cursor over a bytes region with explicit little-endian reads."""

    __slots__ = ("data", "pos", "base_offset")

    def __init__(self, data: bytes, base_offset: int = 0) -> None:
        self.data = data
        self.pos = 0
        #: File offset corresponding to local byte 0 of this region.
        self.base_offset = base_offset

    def take(self, n: int, what: str = "field") -> bytes:
        if self.pos + n > len(self.data):
            raise RefTruncated(
                f"short read of {n} bytes for {what} at local {self.pos}",
                stage=what, byte_offset=self.base_offset + self.pos,
            )
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def u8(self, what: str = "u8") -> int:
        return self.take(1, what)[0]

    def u16(self, what: str = "u16") -> int:
        return int.from_bytes(self.take(2, what), "little")

    def u32(self, what: str = "u32") -> int:
        return int.from_bytes(self.take(4, what), "little")

    def u64(self, what: str = "u64") -> int:
        return int.from_bytes(self.take(8, what), "little")

    def remaining(self) -> int:
        return len(self.data) - self.pos


class BitCursor:
    """MSB-first bit cursor that reads one bit at a time.

    ``pos`` is the number of bits consumed inside ``data``; ``base_byte`` is
    the absolute file byte offset of ``data[0]`` so failures can report the
    exact stream bit offset.
    """

    __slots__ = ("data", "pos", "base_byte", "cap")

    def __init__(self, data: bytes, base_byte: int = 0, unary_cap: int = MAX_UNARY_RUN) -> None:
        self.data = data
        self.pos = 0
        self.base_byte = base_byte
        self.cap = unary_cap

    @property
    def bit_offset(self) -> int:
        return self.base_byte * 8 + self.pos

    def read_bit(self) -> int:
        byte_index = self.pos >> 3
        if byte_index >= len(self.data):
            raise RefTruncated(
                "entropy bitstream truncated while reading a bit",
                stage="entropy", bit_offset=self.bit_offset,
                byte_offset=self.base_byte + byte_index,
            )
        bit = (self.data[byte_index] >> (7 - (self.pos & 7))) & 1
        self.pos += 1
        return bit

    def read(self, n: int) -> int:
        value = 0
        for _ in range(n):
            value = (value << 1) | self.read_bit()
        return value

    def read_unary(self) -> int:
        q = 0
        while self.read_bit() == 0:
            q += 1
            if q > self.cap:
                raise RefTruncated(
                    f"unary run {q} exceeds reference cap {self.cap}",
                    stage="entropy", bit_offset=self.bit_offset,
                )
        return q

    def unused_bits(self) -> int:
        return len(self.data) * 8 - self.pos


# --------------------------------------------------------------------------- #
# Container parse
# --------------------------------------------------------------------------- #

@dataclass
class RefChunk:
    tag: bytes
    payload: bytes
    order: int
    header_offset: int       # file offset of tag
    payload_offset: int      # file offset of payload first byte
    crc_offset: int           # file offset of stored CRC


@dataclass
class RefHeader:
    version: int
    width: int
    height: int
    channels: int
    bits: int
    layout: int
    predictor: int
    entropy: int
    block_rows: int
    flags: int
    reserved: int
    total_samples: int
    raw: dict[str, int] = field(default_factory=dict)

    @property
    def seed_len(self) -> int:
        return (self.channels * self.bits + 7) // 8

    @property
    def sample_bytes(self) -> int:
        return (self.bits + 7) // 8


def parse_header_payload(payload: bytes) -> RefHeader:
    if len(payload) < HDR_FIELDS_LEN:
        raise RefTruncated(
            f"HDR payload {len(payload)}B shorter than {HDR_FIELDS_LEN}B",
            stage="hdr", byte_offset=12,
        )
    v = ByteView(payload, base_offset=12)  # magic(4)+chunk head(8)
    version = v.u8("version")
    width = v.u32("width")
    height = v.u32("height")
    channels = v.u16("channels")
    bits = v.u8("bits")
    layout = v.u8("layout")
    predictor = v.u8("predictor")
    entropy = v.u8("entropy")
    block_rows = v.u16("block_rows")
    flags = v.u8("flags")
    reserved = v.u8("reserved")
    total_samples = v.u64("total_samples")
    if version != 1:
        raise RefFormat(f"unsupported version {version}", stage="hdr", byte_offset=12)
    if layout not in (LAYOUT_PIXEL, LAYOUT_PLANE):
        raise RefFormat(f"unknown layout {layout}", stage="hdr", byte_offset=24)
    if predictor not in PRED_NAMES:
        raise RefFormat(f"unknown predictor {predictor}", stage="hdr", byte_offset=25)
    if entropy not in (ENT_GR, ENT_FIXED):
        raise RefFormat(f"unknown entropy {entropy}", stage="hdr", byte_offset=26)
    if flags != 0 or reserved != 0:
        raise RefFormat("non-zero header flags/reserved", stage="hdr", byte_offset=27)
    if not (1 <= channels <= 64):
        raise RefFormat(f"channels out of range: {channels}", stage="hdr")
    if not (1 <= bits <= 64):
        raise RefFormat(f"bits out of range: {bits}", stage="hdr")
    if width == 0 or height == 0:
        if not (width == 0 and height == 0):
            raise RefFormat("a zero dimension requires W=H=0", stage="hdr")
        if block_rows != 0:
            raise RefFormat("empty image must carry block_rows=0", stage="hdr", byte_offset=27)
    else:
        if width > 100_000 or height > 100_000:
            raise RefFormat("dimension exceeds reference sanity limit", stage="hdr")
        if not (1 <= block_rows <= 65535):
            raise RefFormat(f"block_rows out of range: {block_rows}", stage="hdr", byte_offset=27)
        if width * height * channels > 50_000_000:
            raise RefFormat("total samples exceed reference sanity limit", stage="hdr")
    if total_samples != width * height * channels:
        raise RefFormat(
            f"total_samples {total_samples} != W*H*C {width * height * channels}",
            stage="hdr", byte_offset=31,
        )
    return RefHeader(
        version=version, width=width, height=height, channels=channels, bits=bits,
        layout=layout, predictor=predictor, entropy=entropy, block_rows=block_rows,
        flags=flags, reserved=reserved, total_samples=total_samples,
        raw={
            "predictor_byte_offset": 25, "entropy_byte_offset": 26,
            "layout_byte_offset": 24,
        },
    )


def parse_container(data: bytes) -> tuple[RefHeader, list[RefChunk], RefChunk | None]:
    """Walk the chunk grammar with one cursor, verifying every chunk CRC."""
    if len(data) < 4 or data[:4] != MAGIC:
        raise RefFormat(
            f"bad magic: {data[:4]!r}", stage="magic", byte_offset=0,
        )
    pos = len(MAGIC)
    chunks: list[RefChunk] = []
    order = 0
    while pos < len(data):
        if len(data) - pos < CHUNK_HEAD_LEN:
            raise RefTruncated(
                f"chunk header truncated at file offset {pos} "
                f"({len(data) - pos} bytes left)",
                stage="chunk-header", byte_offset=pos,
            )
        tag = data[pos:pos + 4]
        length = int.from_bytes(data[pos + 4:pos + 8], "little")
        head = data[pos:pos + CHUNK_HEAD_LEN]
        payload_offset = pos + CHUNK_HEAD_LEN
        payload_end = payload_offset + length
        crc_offset = payload_end
        chunk_end = crc_offset + CHUNK_CRC_LEN
        if length > MAX_CHUNK_PAYLOAD:
            raise RefFormat(
                f"chunk {tag!r} declares length {length} beyond limit",
                stage="chunk-length", byte_offset=pos + 4,
            )
        if chunk_end > len(data):
            raise RefTruncated(
                f"chunk {tag!r} at offset {pos}: need {chunk_end} bytes, "
                f"stream has {len(data)}",
                stage="chunk-payload", byte_offset=payload_offset,
            )
        payload = data[payload_offset:payload_end]
        crc_stored = int.from_bytes(data[crc_offset:chunk_end], "little")
        crc_calc = crc32_ieee(head + payload)
        if crc_stored != crc_calc:
            raise RefCrc(
                f"CRC mismatch in chunk {tag!r} at offset {pos}: "
                f"stored {crc_stored:08x} computed {crc_calc:08x}",
                stage="chunk-crc", byte_offset=pos, bit_offset=pos * 8,
            )
        chunks.append(RefChunk(
            tag=tag, payload=payload, order=order, header_offset=pos,
            payload_offset=payload_offset, crc_offset=crc_offset,
        ))
        order += 1
        pos = chunk_end

    if not chunks:
        raise RefFormat("stream has no chunks", stage="container", byte_offset=4)
    if chunks[0].tag != HDR_TAG:
        raise RefFormat("first chunk is not HDR ", stage="container",
                        byte_offset=chunks[0].header_offset)
    hdr_chunks = [c for c in chunks if c.tag == HDR_TAG]
    trl_chunks = [c for c in chunks if c.tag == TRL_TAG]
    if len(hdr_chunks) != 1:
        raise RefFormat(f"expected exactly one HDR chunk, found {len(hdr_chunks)}",
                        stage="container")
    if len(trl_chunks) != 1 or chunks[-1].tag != TRL_TAG:
        raise RefFormat("exactly one TRL chunk must be last", stage="container")
    header = parse_header_payload(hdr_chunks[0].payload)
    return header, chunks, trl_chunks[0]


# --------------------------------------------------------------------------- #
# Coordinate order + independent scanline predictor + stage trace
# --------------------------------------------------------------------------- #

def iter_coords(w: int, h: int, c: int, layout: int, y0: int, nr: int) -> Iterator[tuple[int, int, int]]:
    """Yield ``(x, y, channel)`` in the block's symbol coding order."""
    y1 = y0 + nr
    if layout == LAYOUT_PIXEL:
        for y in range(y0, y1):
            for x in range(w):
                for ch in range(c):
                    yield x, y, ch
    else:
        for ch in range(c):
            for y in range(y0, y1):
                for x in range(w):
                    yield x, y, ch


def paeth_predict(a: int, b: int, c: int) -> int:
    """PNG Paeth with tie order left -> top -> top-left (own implementation)."""
    p = a + b - c
    da, db, dc = abs(p - a), abs(p - b), abs(p - c)
    if da <= db and da <= dc:
        return a
    if db <= dc:
        return b
    return c


def zigzag_decode(u: int) -> int:
    if u < 0:
        raise RefFormat(f"mapped residual negative: {u}", stage="mapping")
    if u & 1:
        return -((u >> 1) + 1)
    return u >> 1


@dataclass
class Stage:
    x: int
    y: int
    c: int
    left: int | None
    top: int | None
    tl: int | None
    predictor_mode: int
    rule: str
    pred: int
    mapped: int
    residual: int
    value: int
    entropy_bit_end: int       # consumed bit position inside entropy region
    entropy_base_byte: int     # absolute file byte of entropy region start


class _ScanlineHistory:
    """Streaming row buffers per channel, driven in coding order."""

    def __init__(self, w: int, channels: int, y0: int) -> None:
        self.w = w
        self.channels = channels
        self.y0 = y0
        self._prev: dict[int, list[int] | None] = {ch: None for ch in range(channels)}
        self._cur: dict[int, list[int] | None] = {ch: None for ch in range(channels)}
        self._cur_y: dict[int, int | None] = {ch: None for ch in range(channels)}

    def neighbors(self, x: int, y: int, ch: int) -> tuple[int | None, int | None, int | None]:
        if self._cur_y[ch] != y:
            if self._cur_y[ch] is not None:
                self._prev[ch] = self._cur[ch]
            self._cur[ch] = [0] * self.w
            self._cur_y[ch] = y
        cur = self._cur[ch]
        prev = self._prev[ch]
        left = cur[x - 1] if x > 0 else None
        top = prev[x] if (y > self.y0 and prev is not None) else None
        tl = prev[x - 1] if (x > 0 and y > self.y0 and prev is not None) else None
        return left, top, tl

    def store(self, x: int, y: int, ch: int, value: int) -> None:
        if self._cur_y[ch] != y:
            self.neighbors(x, y, ch)
        self._cur[ch][x] = value  # type: ignore[index]


def predict_stage(
    mode: int,
    seed: int,
    x: int,
    y: int,
    y0: int,
    left: int | None,
    top: int | None,
    tl: int | None,
) -> tuple[int, str]:
    if x == 0 and y == y0:
        return seed, "anchor-seed"
    if mode == PRED_NONE:
        return 0, "none"
    if mode == PRED_LEFT:
        if left is not None:
            return left, "left"
        if top is not None:
            return top, "left-fallback-top"
        return seed, "left-fallback-seed"
    if mode == PRED_TOP:
        if top is not None:
            return top, "top"
        if left is not None:
            return left, "top-fallback-left"
        return seed, "top-fallback-seed"
    if mode == PRED_AVG:
        if left is not None and top is not None:
            return (left + top) // 2, "avg-floor"
        if left is not None:
            return left, "avg-fallback-left"
        if top is not None:
            return top, "avg-fallback-top"
        return seed, "avg-fallback-seed"
    if mode == PRED_PAETH:
        if left is not None and top is not None and tl is not None:
            return paeth_predict(left, top, tl), "paeth"
        if left is not None:
            return left, "paeth-fallback-left"
        if top is not None:
            return top, "paeth-fallback-top"
        return seed, "paeth-fallback-seed"
    raise RefFormat(f"unknown predictor mode {mode}", stage="hdr")


# --------------------------------------------------------------------------- #
# Block trace + independent decoder
# --------------------------------------------------------------------------- #

@dataclass
class BlockTrace:
    index: int
    y0: int
    row_count: int
    k: int
    bits: int
    seeds: list[int]
    chunk: RefChunk
    seed_offset: int
    entropy_offset: int
    entropy_bytes: bytes
    stages: list[Stage] = field(default_factory=list)
    samples_in_order: list[int] = field(default_factory=list)
    grid: dict[tuple[int, int, int], int] = field(default_factory=dict)

    @property
    def canonical_block_bytes(self) -> bytes:
        """LE serialization of this block's reconstructed symbols in coding order."""
        sb = (self.bits + 7) // 8
        return b"".join(v.to_bytes(sb, "little") for v in self.samples_in_order)


@dataclass
class RefDecodeResult:
    header: RefHeader
    chunks: list[RefChunk]
    trl: RefChunk
    traces: list[BlockTrace]
    grid: dict[tuple[int, int, int], int]
    canonical_raw: bytes
    content_crc_ok: bool
    trl_crc_stored: int
    trl_raw_length: int
    trl_sample_count: int


class IndependentDecoder:
    """Decode an IIC1 byte stream with the independent reference path."""

    def __init__(self, data: bytes) -> None:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("IndependentDecoder expects bytes")
        self.data = bytes(data)
        self.header, self.chunks, self.trl = parse_container(self.data)
        self.blk_chunks = [c for c in self.chunks if c.tag == BLK_TAG]
        self._by_index: dict[int, RefChunk] = {}
        for ch in self.blk_chunks:
            if len(ch.payload) < BLK_META_LEN:
                raise RefTruncated(
                    f"BLK chunk at offset {ch.header_offset} shorter than meta",
                    stage="block-meta", byte_offset=ch.payload_offset,
                )
            idx = int.from_bytes(ch.payload[0:4], "little")
            self._by_index[idx] = ch

    # -- single block recovery by embedded index -------------------------- #

    def block_chunk(self, index: int) -> RefChunk:
        try:
            return self._by_index[index]
        except KeyError:
            raise RefBlockRejected(
                f"no BLK chunk carrying block_index={index} "
                f"(available {sorted(self._by_index)})",
                stage="block-index", block_index=index,
            )

    def decode_block(self, index: int, *, seed_policy: str = "stored") -> BlockTrace:
        """Decode one block from its embedded block index.

        ``seed_policy="stored"`` requires the C seed samples to be present
        in the block payload; a missing seed raises :class:`RefBlockRejected`
        carrying the exact file offset where the seed region should start.
        ``seed_policy="zero"`` is an explicit unsafe experiment that assumes
        zero history; the acceptance's safe default is ``"stored"``.
        """
        chunk = self.block_chunk(index)
        payload = chunk.payload
        base = chunk.payload_offset
        if len(payload) < BLK_META_LEN:
            raise RefBlockRejected(
                f"block {index} metadata truncated",
                stage="block-meta", block_index=index,
                byte_offset=base,
            )
        mv = ByteView(payload, base_offset=base)
        block_index = mv.u32("block_index")
        y0 = mv.u32("y0")
        nr = mv.u16("row_count")
        k = mv.u8("golomb_k")
        if block_index != index:
            raise RefBlockRejected(
                f"chunk embedded index {block_index} != requested {index}",
                stage="block-meta", block_index=index, byte_offset=base,
            )
        h = self.header
        if not (1 <= nr <= h.block_rows):
            raise RefBlockRejected(
                f"block {index} row_count {nr} outside 1..{h.block_rows}",
                stage="block-meta", block_index=index, byte_offset=base + 10,
            )
        if y0 + nr > h.height:
            raise RefBlockRejected(
                f"block {index} band {y0}..{y0 + nr} exceeds height {h.height}",
                stage="block-meta", block_index=index, byte_offset=base + 4,
            )
        if h.entropy == ENT_GR and k > h.bits + 1:
            raise RefBlockRejected(
                f"block {index} k={k} > B+1={h.bits + 1}",
                stage="block-meta", block_index=index, byte_offset=base + 10,
            )

        seed_offset = base + BLK_META_LEN
        seed_len = h.seed_len
        seed_end_local = BLK_META_LEN + seed_len
        if len(payload) < seed_end_local:
            if seed_policy == "zero":
                seeds = [0] * h.channels
                entropy_local = len(payload)
            else:
                raise RefBlockRejected(
                    f"block {index} missing history seeds: payload {len(payload)}B "
                    f"ends before meta+seeds ({seed_end_local}B); seed region "
                    f"expected at file byte {seed_offset}",
                    stage="seed", block_index=index,
                    byte_offset=seed_offset, bit_offset=seed_offset * 8,
                )
        else:
            seed_data = payload[BLK_META_LEN:seed_end_local]
            sr = BitCursor(seed_data, base_byte=seed_offset)
            seeds = [sr.read(h.bits) for _ in range(h.channels)]
            entropy_local = seed_end_local
        entropy_bytes = payload[entropy_local:]
        entropy_offset = base + entropy_local
        trace = BlockTrace(
            index=index, y0=y0, row_count=nr, k=k, bits=h.bits, seeds=seeds,
            chunk=chunk, seed_offset=seed_offset, entropy_offset=entropy_offset,
            entropy_bytes=entropy_bytes,
        )

        symbols = nr * h.width * h.channels
        coords = list(iter_coords(h.width, h.height, h.channels, h.layout, y0, nr))
        if len(coords) != symbols:
            raise RefBlockRejected("coordinate/symbol count mismatch",
                                   stage="entropy", block_index=index)

        cur = BitCursor(entropy_bytes, base_byte=entropy_offset)
        history = _ScanlineHistory(h.width, h.channels, y0)
        top_domain = 1 << h.bits
        try:
            for (x, y, ch) in coords:
                # --- entropy stage: one mapped residual per coordinate ------
                if h.entropy == ENT_GR:
                    q = cur.read_unary()
                    r = cur.read(k) if k else 0
                    u = (q << k) | r
                else:
                    u = cur.read(h.bits + 1)
                code_end_bit = cur.pos
                # --- mapping / prediction / reconstruction stages ----------
                d = zigzag_decode(u)
                left, top, tl = history.neighbors(x, y, ch)
                pred, rule = predict_stage(
                    h.predictor, seeds[ch], x, y, y0, left, top, tl)
                value = pred + d
                if value < 0 or value >= top_domain:
                    raise RefRange(
                        f"block {index} ({x},{y},c={ch}): reconstructed {value} "
                        f"outside [0,{top_domain - 1}] (P={pred}, d={d}, u={u})",
                        stage="range", block_index=index, coord=(x, y, ch),
                        byte_offset=entropy_offset + (code_end_bit // 8),
                        bit_offset=entropy_offset * 8 + code_end_bit,
                    )
                history.store(x, y, ch, value)
                trace.grid[(x, y, ch)] = value
                trace.samples_in_order.append(value)
                trace.stages.append(Stage(
                    x=x, y=y, c=ch, left=left, top=top, tl=tl,
                    predictor_mode=h.predictor, rule=rule, pred=pred, mapped=u,
                    residual=d, value=value, entropy_bit_end=code_end_bit,
                    entropy_base_byte=entropy_offset,
                ))
        except RefRange:
            raise
        except RefError as exc:
            raise RefBlockRejected(
                f"block {index} entropy decode failed: {exc}",
                stage="entropy", block_index=index,
                byte_offset=exc.byte_offset, bit_offset=exc.bit_offset,
                coord=exc.coord,
            ) from exc

        pad = cur.unused_bits()
        if pad < 0 or pad >= 8:
            raise RefBlockRejected(
                f"block {index} entropy padding {pad} bits outside [0,8)",
                stage="padding", block_index=index,
                byte_offset=entropy_offset + len(entropy_bytes),
                bit_offset=cur.bit_offset,
            )
        return trace

    def recover(
        self,
        indices: list[int] | None = None,
        *,
        order: str = "forward",
        seed_policy: str = "stored",
    ) -> tuple[dict[int, BlockTrace], dict[int, RefError]]:
        """Recover blocks independently; one bad block never kills the rest.

        Returns ``(traces_by_index, rejected_by_index)``. ``order="reverse"``
        decodes indices from highest to lowest (blocks stay independent).
        """
        if indices is None:
            indices = sorted(self._by_index)
        seq = list(indices)
        if order == "reverse":
            seq = sorted(seq, reverse=True)
        traces: dict[int, BlockTrace] = {}
        rejected: dict[int, RefError] = {}
        for index in seq:
            try:
                traces[index] = self.decode_block(index, seed_policy=seed_policy)
            except RefError as exc:
                rejected[index] = exc
        return traces, rejected

    # -- whole stream ------------------------------------------------------ #

    def decode_all(self, *, verify_content_crc: bool = True) -> RefDecodeResult:
        h = self.header
        traces: list[BlockTrace] = []
        grid: dict[tuple[int, int, int], int] = {}
        expected_y0 = 0
        for bi, chunk in enumerate(self.blk_chunks):
            idx = int.from_bytes(chunk.payload[0:4], "little") if chunk.payload else -1
            trace = self.decode_block(idx)
            traces.append(trace)
            tg = getattr(trace, "grid", {})
            grid.update(tg)
            if trace.index != bi:
                raise RefFormat(f"block order broken: position {bi} index {trace.index}",
                               stage="block-order", block_index=bi)
            if trace.y0 != expected_y0:
                raise RefFormat(
                    f"block {bi} y0={trace.y0} expected {expected_y0}",
                    stage="block-order", block_index=bi,
                )
            expected_y0 = trace.y0 + trace.row_count
        if expected_y0 != h.height:
            raise RefFormat(
                f"blocks cover through row {expected_y0}, header height {h.height}",
                stage="block-coverage",
            )
        if h.width == 0 and self.blk_chunks:
            raise RefFormat("empty image must not contain BLK chunks", stage="block")

        trl = self.trl
        tv = ByteView(trl.payload, base_offset=trl.payload_offset)
        trl_crc = tv.u32("trl_crc")
        trl_len = tv.u64("raw_length")
        trl_count = tv.u64("sample_count")
        if trl_count != h.total_samples:
            raise RefFormat(f"TRL count {trl_count} != {h.total_samples}", stage="trl")
        expected_raw_len = h.total_samples * h.sample_bytes
        if trl_len != expected_raw_len:
            raise RefFormat(f"TRL raw_length {trl_len} != {expected_raw_len}", stage="trl")

        canonical = self.canonical_raw(grid)
        crc_calc = crc32_ieee(canonical)
        crc_ok = (crc_calc == trl_crc)
        if verify_content_crc and not crc_ok:
            raise RefCrc(
                f"content CRC mismatch: TRL {trl_crc:08x} vs reference recompute "
                f"{crc_calc:08x}",
                stage="content-crc", byte_offset=trl.payload_offset,
                bit_offset=trl.payload_offset * 8,
            )
        return RefDecodeResult(
            header=h, chunks=self.chunks, trl=trl, traces=traces, grid=grid,
            canonical_raw=canonical, content_crc_ok=crc_ok,
            trl_crc_stored=trl_crc, trl_raw_length=trl_len,
            trl_sample_count=trl_count,
        )

    def canonical_raw(self, grid: dict[tuple[int, int, int], int]) -> bytes:
        """Serialize reconstructed samples in the layout's global canonical order."""
        h = self.header
        sb = h.sample_bytes
        out = bytearray()
        if h.layout == LAYOUT_PIXEL:
            for y in range(h.height):
                for x in range(h.width):
                    for ch in range(h.channels):
                        out += grid[(x, y, ch)].to_bytes(sb, "little")
        else:
            for ch in range(h.channels):
                for y in range(h.height):
                    for x in range(h.width):
                        out += grid[(x, y, ch)].to_bytes(sb, "little")
        return bytes(out)


# --------------------------------------------------------------------------- #
# Convenience entry points
# --------------------------------------------------------------------------- #

def reference_decode(data: bytes, *, verify_content_crc: bool = True) -> RefDecodeResult:
    return IndependentDecoder(data).decode_all(verify_content_crc=verify_content_crc)


def strip_ranges(data: bytes) -> list[dict[str, Any]]:
    """Independently cut the stream into strips (BLK bands) with file ranges."""
    _header, chunks, _trl = parse_container(data)
    strips = []
    for order, ch in enumerate(c for c in chunks if c.tag == BLK_TAG):
        idx = int.from_bytes(ch.payload[0:4], "little") if len(ch.payload) >= 4 else -1
        y0 = int.from_bytes(ch.payload[4:8], "little") if len(ch.payload) >= 8 else -1
        nr = int.from_bytes(ch.payload[8:10], "little") if len(ch.payload) >= 10 else -1
        strips.append({
            "order": order, "index": idx, "y0": y0, "row_count": nr,
            "header_offset": ch.header_offset, "payload_offset": ch.payload_offset,
            "payload_end": ch.crc_offset, "crc_offset": ch.crc_offset,
            "chunk_end": ch.crc_offset + 4, "payload_len": len(ch.payload),
        })
    return strips
