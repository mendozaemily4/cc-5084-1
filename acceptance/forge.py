"""Independent IIC1 stream forger used by the acceptance generator.

This is a *third* code path in the verification story: hand-derived stage
tables (seeds + mapped residuals) are packed into a format-compliant IIC1
stream by a small writer that shares no code with ``intimg.codec`` or
``intimg.bitio``. The resulting bytes are then decoded by both the production
decoder (``intimg``) and the independent reference decoder
(``acceptance.reference``); agreement with the hand table is the acceptance
oracle.

The packer accumulates explicit bit values and only serializes bytes at
``finish`` (structurally different from the production accumulator writer).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .reference import (
    BLK_META_LEN,
    HDR_PAYLOAD_LEN,
    HDR_TAG,
    MAGIC,
    TRL_TAG,
    crc32_ieee,
)


class BitListPacker:
    """Append MSB-first bits into a Python list, pack to bytes on finish."""

    __slots__ = ("bits", "symbol_bits")

    def __init__(self) -> None:
        self.bits: list[int] = []
        self.symbol_bits = 0

    def write_bits(self, value: int, n: int) -> None:
        if n == 0:
            return
        if value < 0 or value >= (1 << n):
            raise ValueError(f"value {value} does not fit in {n} bits")
        for shift in range(n - 1, -1, -1):
            self.bits.append((value >> shift) & 1)
        self.symbol_bits += n

    def write_unary(self, q: int) -> None:
        if q < 0:
            raise ValueError("unary quotient must be non-negative")
        self.bits.extend([0] * q)
        self.bits.append(1)
        self.symbol_bits += q + 1

    def finish(self) -> bytes:
        out = bytearray()
        for i in range(0, len(self.bits), 8):
            chunk = self.bits[i:i + 8]
            byte = 0
            for bit in chunk:
                byte = (byte << 1) | bit
            byte <<= 8 - len(chunk)
            out.append(byte)
        return bytes(out)


def le_u8(v: int) -> bytes:
    return bytes((v & 0xFF,))


def le_u16(v: int) -> bytes:
    return v.to_bytes(2, "little")


def le_u32(v: int) -> bytes:
    return v.to_bytes(4, "little")


def le_u64(v: int) -> bytes:
    return v.to_bytes(8, "little")


def pack_hdr_payload(
    *, width: int, height: int, channels: int, bits: int, layout: int,
    predictor: int, entropy: int, block_rows: int,
) -> bytes:
    total = width * height * channels
    payload = b"".join([
        le_u8(1),                 # version
        le_u32(width),
        le_u32(height),
        le_u16(channels),
        le_u8(bits),
        le_u8(layout),
        le_u8(predictor),
        le_u8(entropy),
        le_u16(block_rows),
        le_u8(0),                 # flags
        le_u8(0),                 # reserved
        le_u64(total),
    ])
    assert len(payload) == 27, len(payload)
    return payload + b"\x00" * (HDR_PAYLOAD_LEN - len(payload))


def make_chunk(tag: bytes, payload: bytes) -> bytes:
    head = tag + le_u32(len(payload))
    crc = crc32_ieee(head + payload)
    return head + payload + le_u32(crc)


def pack_trl_payload(crc32_value: int, raw_length: int, sample_count: int) -> bytes:
    return le_u32(crc32_value) + le_u64(raw_length) + le_u64(sample_count)


@dataclass
class ForgeBlock:
    index: int
    y0: int
    row_count: int
    k: int = 0
    #: C seed samples; ``None`` means omit the seed region entirely (the
    #: controlled "missing restart history" artifact, payload = meta only).
    seeds: list[int] | None = field(default_factory=list)
    #: Mapped residuals ``u`` in block coding order.
    us: list[int] = field(default_factory=list)
    entropy_mode: int = 0  # 0 = Golomb-Rice, 1 = fixed B+1


def pack_seeds(seeds: list[int], bits: int, channels: int) -> bytes:
    p = BitListPacker()
    for v in seeds:
        p.write_bits(v, bits)
    raw = p.finish()
    expected = (channels * bits + 7) // 8
    if len(raw) != expected:
        raise AssertionError(f"seed packing {len(raw)} != {expected}")
    return raw


def pack_entropy(us: list[int], *, bits: int, k: int, entropy_mode: int) -> bytes:
    p = BitListPacker()
    if entropy_mode == 1:
        for u in us:
            p.write_bits(u, bits + 1)
    else:
        mask = (1 << k) - 1 if k else 0
        for u in us:
            q = u >> k
            p.write_unary(q)
            if k:
                p.write_bits(u & mask, k)
    return p.finish()


def forge_iic(
    *,
    width: int,
    height: int,
    channels: int,
    bits: int,
    layout: int,
    predictor: int,
    entropy: int,
    block_rows: int,
    blocks: list[ForgeBlock],
    content_crc: int,
) -> bytes:
    """Build a complete IIC1 stream from explicit block stage tables."""
    hdr = pack_hdr_payload(
        width=width, height=height, channels=channels, bits=bits, layout=layout,
        predictor=predictor, entropy=entropy, block_rows=block_rows,
    )
    out = bytearray(MAGIC)
    out += make_chunk(HDR_TAG, hdr)
    for blk in blocks:
        meta = le_u32(blk.index) + le_u32(blk.y0) + le_u16(blk.row_count) + le_u8(blk.k)
        if len(meta) != BLK_META_LEN:
            raise AssertionError("block meta must be 11 bytes")
        payload = bytearray(meta)
        if blk.seeds is not None:
            payload += pack_seeds(blk.seeds, bits, channels)
        if blk.us:
            payload += pack_entropy(
                blk.us, bits=bits, k=blk.k, entropy_mode=blk.entropy_mode or entropy)
        out += make_chunk(b"BLK ", bytes(payload))
    raw_len = width * height * channels * ((bits + 7) // 8)
    trl = pack_trl_payload(content_crc, raw_len, width * height * channels)
    out += make_chunk(TRL_TAG, trl)
    return bytes(out)


def reseal_chunk_crc(stream: bytes, chunk_header_offset: int) -> bytes:
    """Recompute and replace a chunk's CRC after an in-place payload/header edit.

    The chunk layout at ``chunk_header_offset`` is tag(4)|len(4)|payload|crc(4).
    The caller must have mutated the bytes between header and CRC already.
    """
    data = bytearray(stream)
    length = int.from_bytes(data[chunk_header_offset + 4:chunk_header_offset + 8], "little")
    crc_off = chunk_header_offset + 8 + length
    head_payload = bytes(data[chunk_header_offset:crc_off])
    crc = crc32_ieee(head_payload)
    data[crc_off:crc_off + 4] = le_u32(crc)
    return bytes(data)


def patch_byte(stream: bytes, offset: int, value: int) -> bytes:
    data = bytearray(stream)
    data[offset] = value & 0xFF
    return bytes(data)
