"""IIC1 container, encoder and decoder.

Container grammar (all integers little-endian)::

    File        = Magic "IIC1"
                  Chunk(HDR)
                  Chunk(BLK) * nBlocks
                  Chunk(TRL)

    Chunk       = Tag(4 bytes) | Length(u32) | Payload(Length) | Crc32(u32)
                  where Crc32 = CRC32(Tag || Length || Payload)

    HDR payload (exactly 32 bytes)::
        u8   version = 1
        u32  width
        u32  height
        u16  channels
        u8   bits
        u8   layout        (0 pixel-interleaved, 1 planar)
        u8   predictor     (see model.PREDICTOR_*)
        u8   entropy       (0 Golomb-Rice, 1 fixed mapped width)
        u16  block_rows    (rows per independently decodable band)
        u8   flags         (reserved, 0)
        u8   reserved      (0)
        u64  total_samples = width*height*channels
        5 bytes zero padding to 32

    BLK payload::
        u32  block_index
        u32  y0                 (first row of the band)
        u16  row_count
        u8   golomb_k          (0 for fixed-width entropy)
        seed_bytes             ceil(channels*bits/8), C samples of B bits
        entropy_bytes          remainder of the payload

    TRL payload (20 bytes)::
        u32  raw_crc32         CRC32 of canonical LE raw sample bytes
        u64  raw_length        total_samples * ceil(bits/8)
        u64  sample_count

The decoder performs a complete structural parse (bounds + chunk CRCs) before
touching any entropy payload, and afterwards verifies sample range and the
content CRC. Truncated or length-inconsistent streams raise before decode.
"""

from __future__ import annotations

import struct
import time
import zlib
from dataclasses import dataclass, field
from typing import Any

from .bitio import BitReader, BitWriter, BytesReader, ChunkFeed, Reader, read_exact, split_chunks
from .entropy import (
    choose_k,
    decode_fixed,
    decode_golomb_rice,
    encode_fixed,
    encode_golomb_rice,
    map_residual,
    unmap_residual,
)
from .errors import (
    ChecksumError,
    FormatError,
    IntImgError,
    TruncatedStreamError,
    VerificationError,
)
from .model import (
    ENT_GR,
    ENT_RAW,
    ENTROPY_NAMES,
    FORMAT_VERSION,
    LAYOUT_NAMES,
    MAGIC,
    MAX_BLOCK_ROWS,
    PREDICTOR_NAMES,
    Image,
    validate_spec,
)
from .predictors import iter_block_coords, predict_at

HDR_TAG = b"HDR "
BLK_TAG = b"BLK "
TRL_TAG = b"TRL "
KNOWN_TAGS = {HDR_TAG, BLK_TAG, TRL_TAG}

HDR_PAYLOAD_LEN = 32
HDR_STRUCT = struct.Struct("<BIIHBBBBHBBQ")  # 12 fields, 27 bytes
HDR_FIELDS_SIZE = HDR_STRUCT.size  # 27
BLK_META_STRUCT = struct.Struct("<IIHB")  # 11
TRL_STRUCT = struct.Struct("<IQQ")  # 20
CHUNK_FRAMING = 12  # tag(4) + length(4) + crc(4)
MAX_CHUNK_PAYLOAD = 256 * 1024 * 1024


@dataclass
class EncodeOptions:
    predictor: int = 3  # PRED_PAETH
    entropy: int = ENT_GR
    block_rows: int = 8

    def validate(self) -> None:
        if self.predictor not in PREDICTOR_NAMES:
            raise FormatError(f"unknown predictor mode {self.predictor}")
        if self.entropy not in ENTROPY_NAMES:
            raise FormatError(f"unknown entropy mode {self.entropy}")
        if not isinstance(self.block_rows, int) or not (1 <= self.block_rows <= MAX_BLOCK_ROWS):
            raise FormatError(
                f"block_rows must be in 1..{MAX_BLOCK_ROWS}, got {self.block_rows}"
            )


@dataclass
class Chunk:
    tag: bytes
    payload: bytes
    offset: int


@dataclass
class Container:
    chunks: list[Chunk]


@dataclass
class BlockInfo:
    index: int
    y0: int
    row_count: int
    k: int
    seed_bytes: int
    entropy_bytes: int
    entropy_bits: int
    symbols: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "y0": self.y0,
            "rows": self.row_count,
            "k": self.k,
            "seed_bytes": self.seed_bytes,
            "entropy_bytes": self.entropy_bytes,
            "entropy_bits": self.entropy_bits,
            "symbols": self.symbols,
        }


@dataclass
class SegmentRow:
    key: str
    name: str
    bytes: int
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "bytes": self.bytes, "note": self.note}


@dataclass
class EncodeReport:
    total_bytes: int
    raw_reference_bytes: int
    sample_count: int
    bits: int
    width: int
    height: int
    channels: int
    layout: int
    predictor: int
    entropy: int
    block_rows: int
    block_count: int
    entropy_symbol_bits: int
    encode_seconds: float
    segments: list[SegmentRow] = field(default_factory=list)
    blocks: list[BlockInfo] = field(default_factory=list)

    @property
    def compression_ratio(self) -> float:
        return self.raw_reference_bytes / self.total_bytes if self.total_bytes else 0.0

    @property
    def bytes_per_sample(self) -> float:
        return self.total_bytes / self.sample_count if self.sample_count else 0.0

    @property
    def entropy_bits_per_sample(self) -> float:
        return self.entropy_symbol_bits / self.sample_count if self.sample_count else 0.0

    @property
    def predictor_name(self) -> str:
        return PREDICTOR_NAMES.get(self.predictor, str(self.predictor))

    @property
    def entropy_name(self) -> str:
        return ENTROPY_NAMES.get(self.entropy, str(self.entropy))

    @property
    def layout_name(self) -> str:
        return LAYOUT_NAMES.get(self.layout, str(self.layout))

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_bytes": self.total_bytes,
            "raw_reference_bytes": self.raw_reference_bytes,
            "sample_count": self.sample_count,
            "bits": self.bits,
            "width": self.width,
            "height": self.height,
            "channels": self.channels,
            "layout": self.layout,
            "layout_name": LAYOUT_NAMES.get(self.layout, str(self.layout)),
            "predictor": self.predictor,
            "predictor_name": PREDICTOR_NAMES.get(self.predictor, str(self.predictor)),
            "entropy": self.entropy,
            "entropy_name": ENTROPY_NAMES.get(self.entropy, str(self.entropy)),
            "block_rows": self.block_rows,
            "block_count": self.block_count,
            "compression_ratio": round(self.compression_ratio, 4),
            "bytes_per_sample": round(self.bytes_per_sample, 4),
            "entropy_bits_per_sample": round(self.entropy_bits_per_sample, 4),
            "encode_seconds": round(self.encode_seconds, 4),
            "segments": [s.to_dict() for s in self.segments],
            "blocks": [b.to_dict() for b in self.blocks],
        }


@dataclass
class DecodeResult:
    image: Image
    container: Container
    header: dict[str, Any]
    blocks: list[BlockInfo]
    segments: list[SegmentRow]
    crc_verified: bool
    decode_seconds: float

    def report_dict(self) -> dict[str, Any]:
        return {
            "width": self.image.width,
            "height": self.image.height,
            "channels": self.image.channels,
            "bits": self.image.bits,
            "layout": self.image.layout,
            "layout_name": LAYOUT_NAMES.get(self.image.layout, str(self.image.layout)),
            "predictor": self.header["predictor"],
            "predictor_name": PREDICTOR_NAMES.get(self.header["predictor"], "?"),
            "entropy": self.header["entropy"],
            "entropy_name": ENTROPY_NAMES.get(self.header["entropy"], "?"),
            "block_rows": self.header["block_rows"],
            "version": self.header["version"],
            "block_count": len(self.blocks),
            "crc_verified": self.crc_verified,
            "decode_seconds": round(self.decode_seconds, 4),
            "segments": [s.to_dict() for s in self.segments],
            "blocks": [b.to_dict() for b in self.blocks],
        }


# --------------------------------------------------------------------------- #
# Container construction / parsing
# --------------------------------------------------------------------------- #

def make_chunk(tag: bytes, payload: bytes) -> bytes:
    if len(tag) != 4:
        raise ValueError("chunk tag must be exactly 4 bytes")
    if len(payload) > MAX_CHUNK_PAYLOAD:
        raise IntImgError("chunk payload exceeds supported limit")
    head = tag + struct.pack("<I", len(payload))
    crc = zlib.crc32(head + payload) & 0xFFFFFFFF
    return head + payload + struct.pack("<I", crc)


def parse_stream(reader: Reader) -> Container:
    """Parse and fully validate a chunk stream from any byte source.

    Every chunk length is bounds-checked through exact reads and every chunk
    CRC is verified before the returned container is ever decoded.
    """
    magic = read_exact(reader, len(MAGIC), "magic")
    if magic != MAGIC:
        raise FormatError(f"bad magic: expected {MAGIC!r}, got {magic!r}")

    chunks: list[Chunk] = []
    position = len(MAGIC)
    while True:
        head = reader.read(8)
        if not head:
            break  # clean end of file at a chunk boundary
        if len(head) < 8:
            head += read_exact(reader, 8 - len(head), "chunk header")
        tag = head[:4]
        (length,) = struct.unpack("<I", head[4:8])
        if tag not in KNOWN_TAGS:
            raise FormatError(f"unknown chunk tag {tag!r} at offset {position}")
        if length > MAX_CHUNK_PAYLOAD:
            raise FormatError(
                f"chunk {tag!r} declares length {length} beyond limit "
                f"{MAX_CHUNK_PAYLOAD}; refusing to read"
            )
        payload = read_exact(reader, length, f"chunk {tag!r} payload")
        crc_bytes = read_exact(reader, 4, f"chunk {tag!r} CRC")
        (crc_stored,) = struct.unpack("<I", crc_bytes)
        crc_calc = zlib.crc32(head + payload) & 0xFFFFFFFF
        if crc_stored != crc_calc:
            raise ChecksumError(
                f"CRC mismatch in chunk {tag!r} at offset {position}: "
                f"stored {crc_stored:08x}, computed {crc_calc:08x}"
            )
        chunks.append(Chunk(tag=tag, payload=payload, offset=position))
        position += 8 + length + 4

    if not chunks:
        raise FormatError("stream contains no chunks")
    if chunks[0].tag != HDR_TAG:
        raise FormatError("first chunk must be HDR ")
    if chunks[-1].tag != TRL_TAG:
        raise FormatError("last chunk must be TRL ")
    if any(c.tag == TRL_TAG and c is not chunks[-1] for c in chunks):
        raise FormatError("TRL chunk must appear exactly once at the end")
    hdr_seen = sum(1 for c in chunks if c.tag == HDR_TAG)
    if hdr_seen != 1:
        raise FormatError(f"expected exactly one HDR chunk, found {hdr_seen}")
    return Container(chunks=chunks)


def parse_bytes(data: bytes) -> Container:
    return parse_stream(BytesReader(data))


# --------------------------------------------------------------------------- #
# Header helpers
# --------------------------------------------------------------------------- #

def pack_header(image: Image, options: EncodeOptions) -> bytes:
    total = image.width * image.height * image.channels
    block_rows_field = options.block_rows if image.width > 0 and image.height > 0 else 0
    fields = HDR_STRUCT.pack(
        FORMAT_VERSION,
        image.width,
        image.height,
        image.channels,
        image.bits,
        image.layout,
        options.predictor,
        options.entropy,
        block_rows_field,
        0,  # flags
        0,  # reserved
        total,
    )
    if len(fields) != HDR_FIELDS_SIZE:
        raise IntImgError("header struct size mismatch")
    return fields + b"\x00" * (HDR_PAYLOAD_LEN - len(fields))


def unpack_header(payload: bytes) -> dict[str, Any]:
    if len(payload) < HDR_FIELDS_SIZE:
        raise TruncatedStreamError(
            f"HDR payload too short: {len(payload)} < {HDR_FIELDS_SIZE}"
        )
    (
        version,
        width,
        height,
        channels,
        bits,
        layout,
        predictor,
        entropy,
        block_rows,
        flags,
        reserved,
        total_samples,
    ) = HDR_STRUCT.unpack_from(payload, 0)
    if version != FORMAT_VERSION:
        raise FormatError(f"unsupported format version {version}")
    if layout not in LAYOUT_NAMES:
        raise FormatError(f"unknown row organization/layout {layout}")
    if predictor not in PREDICTOR_NAMES:
        raise FormatError(f"unknown predictor mode {predictor}")
    if entropy not in ENTROPY_NAMES:
        raise FormatError(f"unknown entropy mode {entropy}")
    if flags != 0 or reserved != 0:
        raise FormatError(f"unsupported header flags/reserved: flags={flags}, reserved={reserved}")
    validate_spec(width, height, channels, bits)
    if total_samples != width * height * channels:
        raise FormatError(
            f"header total_samples={total_samples} disagrees with "
            f"W*H*C={width * height * channels}"
        )
    if width == 0 and height == 0:
        if block_rows != 0:
            raise FormatError(f"empty image header must carry block_rows=0, got {block_rows}")
    elif not (1 <= block_rows <= MAX_BLOCK_ROWS):
        raise FormatError(f"invalid block_rows {block_rows}")
    return {
        "version": version,
        "width": width,
        "height": height,
        "channels": channels,
        "bits": bits,
        "layout": layout,
        "predictor": predictor,
        "entropy": entropy,
        "block_rows": block_rows,
        "flags": flags,
        "total_samples": total_samples,
    }


def canonical_crc_and_length(samples: list[int], bits: int) -> tuple[int, int]:
    sb = (bits + 7) // 8
    crc = 0
    top = 1 << bits
    for v in samples:
        if v < 0 or v >= top:
            raise VerificationError(f"sample {v} outside {bits}-bit range during CRC")
        crc = zlib.crc32(v.to_bytes(sb, "little"), crc)
    return crc & 0xFFFFFFFF, len(samples) * sb


# --------------------------------------------------------------------------- #
# Encoder
# --------------------------------------------------------------------------- #

def encode_image(
    image: Image,
    options: EncodeOptions | dict[str, Any] | None = None,
) -> tuple[bytes, EncodeReport]:
    """Encode ``image`` and return ``(iic_bytes, report)``."""
    started = time.perf_counter()
    image.validate_values()
    if options is None:
        opts = EncodeOptions()
    elif isinstance(options, EncodeOptions):
        opts = options
    elif isinstance(options, dict):
        opts = EncodeOptions(**options)
    else:
        raise TypeError("options must be EncodeOptions, dict or None")
    opts.validate()

    w, h, c, b = image.width, image.height, image.channels, image.bits
    n_samples = w * h * c
    block_rows = opts.block_rows if h > 0 else 1
    seed_len = (c * b + 7) // 8 if c > 0 else 0

    hdr_payload = pack_header(image, opts)
    chunks: list[bytes] = [make_chunk(HDR_TAG, hdr_payload)]

    block_infos: list[BlockInfo] = []
    meta_bytes_total = 0
    seed_bytes_total = 0
    entropy_bytes_total = 0
    entropy_bits_total = 0
    block_count = 0

    for bi, y0 in enumerate(range(0, h, block_rows)):
        nr = min(block_rows, h - y0)
        seeds = [image.get(0, y0, ch) for ch in range(c)]

        seed_writer = BitWriter()
        for value in seeds:
            seed_writer.write_bits(value, b)
        seed_bytes = seed_writer.finish()
        if len(seed_bytes) != seed_len:
            raise IntImgError("internal seed packing length mismatch")

        mapped: list[int] = []
        for x, y, ch in iter_block_coords(w, h, c, image.layout, y0, nr):
            idx = image.index(x, y, ch)
            pred = predict_at(
                image.samples, image, x, y, ch, y0, opts.predictor, seeds[ch]
            )
            mapped.append(map_residual(image.samples[idx] - pred))

        ent_writer = BitWriter()
        if opts.entropy == ENT_GR:
            k = choose_k(mapped, max_k=b + 1)
            encode_golomb_rice(ent_writer, mapped, k)
        else:
            k = 0
            encode_fixed(ent_writer, mapped, b + 1)
        entropy_bytes = ent_writer.finish()

        meta = BLK_META_STRUCT.pack(bi, y0, nr, k)
        payload = meta + seed_bytes + entropy_bytes
        chunks.append(make_chunk(BLK_TAG, payload))

        info = BlockInfo(
            index=bi,
            y0=y0,
            row_count=nr,
            k=k,
            seed_bytes=len(seed_bytes),
            entropy_bytes=len(entropy_bytes),
            entropy_bits=ent_writer.symbol_bits,
            symbols=nr * w * c,
        )
        block_infos.append(info)
        block_count += 1
        meta_bytes_total += len(meta)
        seed_bytes_total += len(seed_bytes)
        entropy_bytes_total += len(entropy_bytes)
        entropy_bits_total += ent_writer.symbol_bits

    crc, raw_len = canonical_crc_and_length(image.samples, b)
    trl_payload = TRL_STRUCT.pack(crc, raw_len, n_samples)
    chunks.append(make_chunk(TRL_TAG, trl_payload))

    data = MAGIC + b"".join(chunks)
    elapsed = time.perf_counter() - started

    hdr_chunk_bytes = CHUNK_FRAMING + HDR_PAYLOAD_LEN
    trl_chunk_bytes = CHUNK_FRAMING + TRL_STRUCT.size
    blk_framing = CHUNK_FRAMING * block_count
    total = len(data)
    segments = [
        SegmentRow("magic", "容器魔数 IIC1", len(MAGIC), "4 bytes"),
        SegmentRow("hdr", "文件头 HDR", hdr_chunk_bytes, f"payload {HDR_PAYLOAD_LEN}B + 分帧 {CHUNK_FRAMING}B"),
        SegmentRow("blk_meta", "块元数据 BLK meta", meta_bytes_total, f"{BLK_META_STRUCT.size}B × {block_count}"),
        SegmentRow("seed", "块首种子样本 seeds", seed_bytes_total, f"{seed_len}B × {block_count}"),
        SegmentRow("entropy", "熵编码残差 entropy", entropy_bytes_total, "Golomb-Rice / fixed-width 位流"),
        SegmentRow("blk_framing", "块分帧 (tag/len/CRC)", blk_framing, f"{CHUNK_FRAMING}B × {block_count}"),
        SegmentRow("trl", "尾校验 TRL", trl_chunk_bytes, f"payload {TRL_STRUCT.size}B + 分帧 {CHUNK_FRAMING}B"),
    ]
    accounted = sum(s.bytes for s in segments)
    if accounted != total:
        raise IntImgError(
            f"segment accounting {accounted} != stream size {total}; internal bug"
        )

    report = EncodeReport(
        total_bytes=total,
        raw_reference_bytes=n_samples * image.sample_bytes,
        sample_count=n_samples,
        bits=b,
        width=w,
        height=h,
        channels=c,
        layout=image.layout,
        predictor=opts.predictor,
        entropy=opts.entropy,
        block_rows=block_rows if h > 0 else 0,
        block_count=block_count,
        entropy_symbol_bits=entropy_bits_total,
        encode_seconds=elapsed,
        segments=segments,
        blocks=block_infos,
    )
    return data, report


# --------------------------------------------------------------------------- #
# Decoder
# --------------------------------------------------------------------------- #

def decode_container(container: Container) -> DecodeResult:
    started = time.perf_counter()

    hdr_chunk = container.chunks[0]
    header = unpack_header(hdr_chunk.payload)
    w = header["width"]
    h = header["height"]
    c = header["channels"]
    b = header["bits"]
    layout = header["layout"]
    pred_mode = header["predictor"]
    entropy_mode = header["entropy"]
    block_rows = header["block_rows"]
    n_samples = w * h * c

    image = Image(width=w, height=h, channels=c, bits=b, layout=layout,
                  samples=[0] * n_samples)

    blk_chunks = [ch for ch in container.chunks if ch.tag == BLK_TAG]
    trl_chunks = [ch for ch in container.chunks if ch.tag == TRL_TAG]
    if len(trl_chunks) != 1:
        raise FormatError("missing or duplicated TRL chunk")
    trl_payload = trl_chunks[0].payload
    if len(trl_payload) < TRL_STRUCT.size:
        raise TruncatedStreamError("TRL payload truncated")
    crc_stored, raw_len_stored, count_stored = TRL_STRUCT.unpack(trl_payload[: TRL_STRUCT.size])
    if count_stored != n_samples:
        raise FormatError(
            f"TRL sample_count {count_stored} != header W*H*C {n_samples}"
        )
    sb = (b + 7) // 8
    if raw_len_stored != n_samples * sb:
        raise FormatError(
            f"TRL raw_length {raw_len_stored} != expected {n_samples * sb} "
            f"({n_samples} samples × {sb} bytes)"
        )

    seed_len = (c * b + 7) // 8 if c else 0
    block_infos: list[BlockInfo] = []
    expected_y0 = 0
    meta_total = seed_total = entropy_total = 0
    entropy_bits_total = 0

    for bi, chunk in enumerate(blk_chunks):
        payload = chunk.payload
        if len(payload) < BLK_META_STRUCT.size:
            raise TruncatedStreamError(f"BLK #{bi} metadata truncated")
        meta = BLK_META_STRUCT.unpack_from(payload, 0)
        block_index, y0, nr, k = meta
        if block_index != bi:
            raise FormatError(f"block index order broken: expected {bi}, got {block_index}")
        if y0 != expected_y0:
            raise FormatError(
                f"block #{bi} starts at y0={y0}, expected {expected_y0} "
                "(blocks must be contiguous row bands)"
            )
        if not (1 <= nr <= block_rows):
            raise FormatError(f"block #{bi} row_count {nr} outside 1..{block_rows}")
        if y0 + nr > h:
            raise FormatError(f"block #{bi} band rows {y0}..{y0 + nr} exceeds height {h}")
        if entropy_mode == ENT_GR and k > b + 1:
            raise FormatError(f"block #{bi} Golomb k={k} exceeds bits+1={b + 1}")

        seed_end = BLK_META_STRUCT.size + seed_len
        if len(payload) < seed_end:
            raise TruncatedStreamError(
                f"block #{bi} payload {len(payload)}B shorter than "
                f"meta+seeds {seed_end}B"
            )
        seed_data = payload[BLK_META_STRUCT.size : seed_end]
        entropy_data = payload[seed_end:]

        seed_reader = BitReader(seed_data)
        seeds = [seed_reader.read_bits(b) for _ in range(c)]

        reader = BitReader(entropy_data)
        symbols = nr * w * c
        if entropy_mode == ENT_GR:
            us = decode_golomb_rice(reader, symbols, k)
        else:
            us = decode_fixed(reader, symbols, b + 1)

        pad = reader.padding_bits_left()
        if pad < 0 or pad >= 8:
            raise FormatError(
                f"block #{bi} entropy region has {pad} unused bits after "
                f"{symbols} symbols (trailing/extra bytes or length mismatch)"
            )

        coords = list(iter_block_coords(w, h, c, layout, y0, nr))
        if len(coords) != symbols or len(us) != symbols:
            raise IntImgError("internal coordinate/symbol count mismatch")
        for (x, y, ch), u in zip(coords, us):
            d = unmap_residual(u)
            pred = predict_at(
                image.samples, image, x, y, ch, y0, pred_mode, seeds[ch]
            )
            value = pred + d
            if value < 0 or value >= (1 << b):
                raise VerificationError(
                    f"block #{bi} sample ({x},{y},c={ch}) reconstructed as "
                    f"{value} outside [0, { (1 << b) - 1 }] (residual/prediction "
                    f"arithmetic or corrupted stream)"
                )
            image.samples[image.index(x, y, ch)] = value

        info = BlockInfo(
            index=bi,
            y0=y0,
            row_count=nr,
            k=k,
            seed_bytes=len(seed_data),
            entropy_bytes=len(entropy_data),
            entropy_bits=reader.symbol_bits,
            symbols=symbols,
        )
        block_infos.append(info)
        meta_total += BLK_META_STRUCT.size
        seed_total += len(seed_data)
        entropy_total += len(entropy_data)
        entropy_bits_total += reader.symbol_bits
        expected_y0 = y0 + nr

    if expected_y0 != h:
        raise FormatError(
            f"blocks cover rows 0..{expected_y0} but header height is {h}; "
            "missing tail block"
        )
    if h == 0 and blk_chunks:
        raise FormatError("empty image must not contain BLK chunks")

    crc_calc, _ = canonical_crc_and_length(image.samples, b)
    if crc_calc != crc_stored:
        raise ChecksumError(
            f"content CRC mismatch: stream says {crc_stored:08x}, "
            f"recomputed {crc_calc:08x}; decoded samples are corrupt"
        )

    total = _container_size(container)
    segments = [
        SegmentRow("magic", "容器魔数 IIC1", len(MAGIC)),
        SegmentRow("hdr", "文件头 HDR", _chunk_total(container.chunks[0]),
                   f"payload {HDR_PAYLOAD_LEN}B + 分帧 {CHUNK_FRAMING}B"),
        SegmentRow("blk_meta", "块元数据 BLK meta", meta_total,
                   f"{BLK_META_STRUCT.size}B × {len(block_infos)}"),
        SegmentRow("seed", "块首种子样本 seeds", seed_total,
                   f"{seed_len}B × {len(block_infos)}"),
        SegmentRow("entropy", "熵编码残差 entropy", entropy_total,
                   f"symbol bits {entropy_bits_total}"),
        SegmentRow("blk_framing", "块分帧 (tag/len/CRC)",
                   CHUNK_FRAMING * len(block_infos),
                   f"{CHUNK_FRAMING}B × {len(block_infos)}"),
        SegmentRow("trl", "尾校验 TRL", _chunk_total(trl_chunks[0]),
                   f"payload {TRL_STRUCT.size}B + 分帧 {CHUNK_FRAMING}B"),
    ]
    accounted = sum(s.bytes for s in segments)
    if accounted != total:
        raise IntImgError(f"decode segment accounting {accounted} != container {total}")

    elapsed = time.perf_counter() - started
    return DecodeResult(
        image=image,
        container=container,
        header=header,
        blocks=block_infos,
        segments=segments,
        crc_verified=True,
        decode_seconds=elapsed,
    )


def _chunk_total(chunk: Chunk) -> int:
    return CHUNK_FRAMING + len(chunk.payload)


def _container_size(container: Container) -> int:
    return len(MAGIC) + sum(_chunk_total(c) for c in container.chunks)


def decode_bytes(data: bytes) -> DecodeResult:
    """Full decode of an in-memory IIC1 byte string."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("decode_bytes expects bytes")
    return decode_container(parse_bytes(bytes(data)))


def decode_reader(reader: Reader) -> DecodeResult:
    """Decode from any :class:`Reader` (file, pipe, chunk feed, ...)."""
    return decode_container(parse_stream(reader))


def decode_chunks(data: bytes, chunk_sizes: list[int]) -> dict[int, DecodeResult]:
    """Decode the same stream once per fixed input chunk size.

    This is the explicit "read the same compressed stream from different
    input chunking" check: every chunk boundary layout must yield the same
    reconstructed image as :func:`decode_bytes`.
    """
    results: dict[int, DecodeResult] = {}
    for size in chunk_sizes:
        feed = ChunkFeed(split_chunks(data, size))
        results[size] = decode_reader(feed)
    return results


def images_equal(a: Image, b: Image) -> bool:
    return (
        a.width == b.width
        and a.height == b.height
        and a.channels == b.channels
        and a.bits == b.bits
        and a.layout == b.layout
        and a.samples == b.samples
    )
