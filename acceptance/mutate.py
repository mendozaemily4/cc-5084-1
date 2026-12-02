"""Controlled, reproducible code-stream mutations for acceptance testing.

Every mutation records the exact file/bit offset it touches. Mutations may
either break a chunk CRC (raw tampering) or re-seal the affected chunk CRC so
the container stays internally consistent (controlled *semantic* mutation,
e.g. flipping a mode bit and letting the decoders face an alternative stream).

The module is pure bytes work plus the independent CRC helper; it never calls
the production decoder.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, replace
from typing import Any

from .forge import patch_byte, reseal_chunk_crc
from .reference import (
    BLK_META_LEN,
    HDR_TAG,
    MAGIC,
    parse_container,
    strip_ranges,
)

# HDR payload field file offsets (magic 4 + chunk head 8 + payload offset).
HDR_LAYOUT_OFFSET = 4 + 8 + 12
HDR_PREDICTOR_OFFSET = 4 + 8 + 13
HDR_ENTROPY_OFFSET = 4 + 8 + 14
HDR_BLOCK_ROWS_OFFSET = 4 + 8 + 15
HDR_CHUNK_HEADER_OFFSET = len(MAGIC)
HDR_CRC_OFFSET = HDR_CHUNK_HEADER_OFFSET + 8 + 32  # 44


@dataclass
class Mutation:
    mid: str
    kind: str                 # byte-flip | byte-set | hdr-field | seed-byte
    description: str
    offset: int | None = None
    xor: int = 0xFF
    value: int | None = None
    field: str | None = None  # predictor | entropy | layout
    block_index: int | None = None
    reseal: bool = False
    expect: str = "reject"    # reject | cert-reject | decode-ok
    expect_stage: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def hdr_field_offset(field: str) -> int:
    return {
        "layout": HDR_LAYOUT_OFFSET,
        "predictor": HDR_PREDICTOR_OFFSET,
        "entropy": HDR_ENTROPY_OFFSET,
        "block_rows": HDR_BLOCK_ROWS_OFFSET,
    }[field]


def block_seed_offset(stream: bytes, block_index: int) -> int:
    """File byte offset of the first seed byte of ``block_index``."""
    for strip in strip_ranges(stream):
        if strip["index"] == block_index:
            return strip["payload_offset"] + BLK_META_LEN
    raise KeyError(f"block {block_index} not found")


def block_chunk_header_offset(stream: bytes, block_index: int) -> int:
    for strip in strip_ranges(stream):
        if strip["index"] == block_index:
            return strip["header_offset"]
    raise KeyError(f"block {block_index} not found")


def chunk_header_for_payload_offset(stream: bytes, byte_offset: int) -> int:
    """Find the chunk header whose [payload, crc] range contains byte_offset."""
    _hdr, chunks, _trl = parse_container(stream)
    for ch in chunks:
        if ch.payload_offset <= byte_offset < ch.crc_offset + 4:
            return ch.header_offset
    # Byte may be in the chunk header itself.
    for ch in chunks:
        if ch.header_offset <= byte_offset < ch.payload_offset:
            return ch.header_offset
    raise KeyError(f"no chunk covers offset {byte_offset}")


def apply_mutation(stream: bytes, m: Mutation) -> tuple[bytes, dict[str, Any]]:
    """Return ``(mutated_stream, injection_info)``."""
    info: dict[str, Any] = {"mutation_id": m.mid, "kind": m.kind,
                             "description": m.description, "reseal": m.reseal}
    data = bytes(stream)

    if m.kind == "byte-flip":
        if m.offset is None:
            raise ValueError("byte-flip requires offset")
        old = data[m.offset]
        data = bytearray(data)
        data[m.offset] ^= m.xor
        data = bytes(data)
        info.update({"byte_offset": m.offset, "bit_offset": m.offset * 8,
                     "old_byte": old, "new_byte": data[m.offset],
                     "xor": m.xor})
        try:
            chunk_off = chunk_header_for_payload_offset(stream, m.offset)
        except KeyError:
            chunk_off = None  # offset lives in the magic prefix
        info["chunk_header_offset"] = chunk_off
        if m.reseal:
            if chunk_off is None:
                raise ValueError("cannot reseal: mutation offset is outside chunks")
            data = reseal_chunk_crc(data, chunk_off)
            info["crc_resealed"] = True

    elif m.kind == "byte-set":
        if m.offset is None or m.value is None:
            raise ValueError("byte-set requires offset and value")
        old = data[m.offset]
        data = patch_byte(data, m.offset, m.value)
        info.update({"byte_offset": m.offset, "bit_offset": m.offset * 8,
                     "old_byte": old, "new_byte": m.value})
        try:
            chunk_off = chunk_header_for_payload_offset(stream, m.offset)
        except KeyError:
            chunk_off = None
        info["chunk_header_offset"] = chunk_off
        if m.reseal:
            if chunk_off is None:
                raise ValueError("cannot reseal: mutation offset is outside chunks")
            data = reseal_chunk_crc(data, chunk_off)
            info["crc_resealed"] = True

    elif m.kind == "hdr-field":
        if m.field is None:
            raise ValueError("hdr-field requires field")
        off = hdr_field_offset(m.field)
        old = data[off]
        if m.value is None:
            new = old ^ m.xor
        else:
            new = m.value
        data = patch_byte(data, off, new)
        info.update({"field": m.field, "byte_offset": off,
                     "bit_offset": off * 8, "old_byte": old, "new_byte": new,
                     "chunk_header_offset": HDR_CHUNK_HEADER_OFFSET})
        if m.reseal:
            data = reseal_chunk_crc(data, HDR_CHUNK_HEADER_OFFSET)
            info["crc_resealed"] = True

    elif m.kind == "seed-byte":
        if m.block_index is None:
            raise ValueError("seed-byte requires block_index")
        off = block_seed_offset(data, m.block_index)
        old = data[off]
        new = m.value if m.value is not None else old ^ m.xor
        data = patch_byte(data, off, new)
        chunk_off = block_chunk_header_offset(stream, m.block_index)
        info.update({"block_index": m.block_index, "byte_offset": off,
                     "bit_offset": off * 8, "old_byte": old, "new_byte": new,
                     "chunk_header_offset": chunk_off})
        if m.reseal:
            data = reseal_chunk_crc(data, chunk_off)
            info["crc_resealed"] = True
    else:
        raise ValueError(f"unknown mutation kind {m.kind!r}")

    info["mutated_len"] = len(data)
    return data, info


def standard_mutation_catalog(case_id: str) -> list[Mutation]:
    """The controlled mutation set run against every legal case stream."""
    return [
        Mutation("flip-magic", "byte-flip", "翻转魔数首字节（无重封）",
                 offset=0, xor=0xFF, reseal=False, expect="reject",
                 expect_stage="magic"),
        Mutation("flip-hdr-predictor-raw", "hdr-field",
                 "翻转 HDR 预测模式位但不重封 CRC", field="predictor",
                 xor=0xFF, reseal=False, expect="reject",
                 expect_stage="chunk-crc"),
        Mutation("flip-hdr-length", "byte-set",
                 "伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位）",
                 offset=8, value=0xFF, reseal=False, expect="reject",
                 expect_stage="chunk-crc"),
        Mutation("flip-blk-index", "byte-flip",
                 "翻转首个 BLK 块索引字节（无重封）",
                 offset=None, xor=0xFF, reseal=False, expect="reject",
                 expect_stage="chunk-crc"),
        Mutation("flip-entropy-byte", "byte-flip",
                 "翻转熵区中部字节（无重封）", offset=None, xor=0xFF,
                 reseal=False, expect="reject", expect_stage="chunk-crc"),
        Mutation("flip-trl-crc", "byte-flip",
                 "翻转 TRL CRC 首字节（无重封）", offset=None, xor=0xFF,
                 reseal=False, expect="reject", expect_stage="chunk-crc"),
    ]


def semantic_mode_mutation(*, field: str = "predictor", value: int = 1) -> Mutation:
    """Mode-bit change with a valid re-sealed container (controlled semantic mutant)."""
    return Mutation(
        mid=f"reseal-{field}-to-{value}", kind="hdr-field",
        description=f"受控变异：HDR {field} 改为 {value} 并重算 chunk CRC",
        field=field, value=value, reseal=True,
        expect="cert-reject", expect_stage="provenance",
    )


def semantic_entropy_switch() -> Mutation:
    return Mutation(
        mid="reseal-entropy-switch", kind="hdr-field",
        description="受控变异：熵路径 GR↔固定位宽切换并重算 CRC",
        field="entropy", value=1, reseal=True,
        expect="reject", expect_stage="entropy",
    )


def resealed_seed_mutation(block_index: int, new_value: int) -> Mutation:
    return Mutation(
        mid=f"reseal-seed-b{block_index}-{new_value}", kind="seed-byte",
        description=f"受控变异：块 {block_index} 首种子改为 {new_value} 并重封 CRC",
        block_index=block_index, value=new_value, reseal=True,
        expect="grid-diverge", expect_stage="seed",
    )


def resolve_standard_mutations(stream: bytes) -> list[Mutation]:
    """Fill the layout-dependent offsets of :func:`standard_mutation_catalog`.

    Offsets that depend on the actual stream (first BLK index byte, a middle
    entropy byte, the TRL CRC bytes) are resolved from the independent strip
    walk before any mutation is applied.
    """
    muts = standard_mutation_catalog("")
    header, _chunks, trl = parse_container(stream)
    strips = strip_ranges(stream)
    first = strips[0]
    seed_len = header.seed_len
    ent_off = first["payload_offset"] + BLK_META_LEN + seed_len
    ent_len = first["payload_len"] - BLK_META_LEN - seed_len
    entropy_target = ent_off + (max(1, ent_len) // 2) if ent_len > 0 else first["payload_end"] - 1

    resolved: list[Mutation] = []
    for m in muts:
        if m.kind in ("hdr-field", "seed-byte"):
            # apply_mutation resolves these from field name / block index.
            resolved.append(m)
        elif m.offset is not None:
            resolved.append(m)
        elif m.mid == "flip-blk-index":
            resolved.append(replace(m, offset=first["payload_offset"]))
        elif m.mid == "flip-entropy-byte":
            resolved.append(replace(m, offset=entropy_target))
        elif m.mid == "flip-trl-crc":
            resolved.append(replace(m, offset=trl.crc_offset))
        else:
            raise ValueError(f"cannot resolve offset for mutation {m.mid}")
    return resolved
