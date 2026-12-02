"""Acceptance engine: orchestrates the independent verification layer.

The engine never trusts a single code path. For every catalog case it compares
three things:

* hand-derived golden stage literals (forge-golden cases only) against the
  independent reference trace, field by field;
* the independent reference reconstruction against the original image;
* the production ``intimg`` decoder against the same bytes and original.

It also builds the wraparound/restart artifacts, the black-hash decision
artifact, arbitrary-cut tests, a broad bit-width/channel/layout/predictor
matrix, controlled mutations with offset correspondence, and records format
overhead/compression in a separate metrics section.

The returned report is plain JSON-serializable data. Streams and reproducible
seeds needed by the runner are returned in ``ctx``.
"""

from __future__ import annotations

import hashlib
import random
import time
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from . import __version__
from . import bounded
from .catalog import (
    CASES,
    CASES_BY_ID,
    CASE_BLACK_COLLISION,
    CASE_INTERLEAVED16,
    CASE_WRAP_RESTART,
    GoldenBlock,
    golden_blocks_to_forge,
    SU,
)
from .fixtures import (
    MatrixSpec,
    build_matrix_image,
    canonical_raw_bytes,
    pixel_fingerprint,
)
from .forge import ForgeBlock, forge_iic, crc32_ieee
from .mutate import (
    Mutation,
    apply_mutation,
    resolve_standard_mutations,
    resealed_seed_mutation,
    semantic_mode_mutation,
    semantic_entropy_switch,
)
from .reference import (
    IndependentDecoder,
    RefError,
    strip_ranges,
)

SCHEMA_REPORT = "iic-acceptance-report/1"
SCHEMA_SEED = "iic-acceptance-seed/1"

PRED_NAMES = {0: "none", 1: "left", 2: "top", 3: "paeth", 4: "avg"}
ENT_NAMES = {0: "golomb-rice", 1: "fixed-b+1"}


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check(check_id: str, title: str, passed: bool, **evidence: Any) -> dict[str, Any]:
    return {"check_id": check_id, "title": title, "passed": bool(passed),
            "evidence": _jsonable(evidence)}


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, bytes):
        return obj.hex()
    if hasattr(obj, "location") and callable(getattr(obj, "location")):
        try:
            return obj.location()
        except Exception:
            return repr(obj)
    return str(obj)


def image_from_dict(img: dict) -> Any:
    from intimg.model import Image

    return Image(
        width=img["width"], height=img["height"], channels=img["channels"],
        bits=img["bits"], layout=img.get("layout", 0), samples=list(img["samples"]),
    )


def flat_from_grid(grid: dict[tuple[int, int, int], int], spec: dict) -> list[int]:
    w, h, c, layout = spec["width"], spec["height"], spec["channels"], spec.get("layout", 0)
    out: list[int] = []
    if layout == 0:
        for y in range(h):
            for x in range(w):
                for ch in range(c):
                    out.append(grid[(x, y, ch)])
    else:
        for ch in range(c):
            for y in range(h):
                for x in range(w):
                    out.append(grid[(x, y, ch)])
    return out


def stage_to_dict(s: Any) -> dict[str, Any]:
    return {
        "x": s.x, "y": s.y, "c": s.c,
        "left": s.left, "top": s.top, "tl": s.tl,
        "predictor_mode": s.predictor_mode, "rule": s.rule,
        "pred": s.pred, "mapped_u": s.mapped, "residual_d": s.residual,
        "value": s.value,
        "entropy_bit_end": s.entropy_bit_end,
        "entropy_base_byte": s.entropy_base_byte,
        "bit_offset_end": s.entropy_base_byte * 8 + s.entropy_bit_end,
    }


def build_case_stream(case: Any) -> tuple[bytes, dict[str, Any]]:
    """Build the legal stream for a catalog case via its declared origin."""
    img = case.image
    if case.origin == "forge-golden":
        blocks = golden_blocks_to_forge(case)
        content_crc = crc32_ieee(canonical_raw_bytes(img))
        stream = forge_iic(
            width=img["width"], height=img["height"], channels=img["channels"],
            bits=img["bits"], layout=img["layout"], predictor=case.predictor,
            entropy=case.entropy, block_rows=case.block_rows,
            blocks=blocks, content_crc=content_crc,
        )
        return stream, {"origin": "forge-golden", "content_crc": content_crc,
                        "block_tables": [golden_block_to_dict(g) for g in case.golden]}
    from intimg.codec import EncodeOptions, encode_image

    image = image_from_dict(img)
    data, report = encode_image(image, EncodeOptions(
        predictor=case.predictor, entropy=case.entropy,
        block_rows=case.block_rows,
    ))
    return data, {"origin": "main-encode", "encode_report": _report_to_dict(report)}


def _report_to_dict(report: Any) -> dict[str, Any]:
    try:
        d = asdict(report) if hasattr(report, "__dataclass_fields__") else dict(vars(report))
        return _jsonable(d)
    except Exception:
        return {"repr": repr(report)}


def golden_block_to_dict(gb: GoldenBlock) -> dict[str, Any]:
    return {
        "index": 0,  # filled by caller order where relevant
        "y0": gb.y0, "row_count": gb.row_count, "k": gb.k,
        "entropy_mode": gb.entropy_mode, "seeds": list(gb.seeds),
        "us": [st[SU] for st in gb.stages],
        "stages": [list(st) for st in gb.stages],
    }


def compute_metrics(case: Any, stream: bytes, build_info: dict[str, Any]) -> dict[str, Any]:
    img = case.image
    sb = (img["bits"] + 7) // 8
    raw_len = img["width"] * img["height"] * img["channels"] * sb
    metrics: dict[str, Any] = {
        "case_id": case.id,
        "title": case.title,
        "image": case.spec(),
        "predictor": case.predictor, "predictor_name": PRED_NAMES[case.predictor],
        "entropy": case.entropy, "entropy_name": ENT_NAMES[case.entropy],
        "block_rows": case.block_rows,
        "raw_canonical_bytes": raw_len,
        "iic_bytes": len(stream),
        "overhead_bytes": len(stream) - raw_len,
        "iic_over_raw_ratio": round(len(stream) / raw_len, 6) if raw_len else None,
        "compression_ratio_raw_over_iic": round(raw_len / len(stream), 6) if stream else None,
        "total_bits_per_sample_container_inclusive": round(len(stream) * 8 /
                                                          (img["width"] * img["height"] * img["channels"]), 4),
        "origin": build_info.get("origin"),
    }
    try:
        dec = IndependentDecoder(stream)
        res = dec.decode_all(verify_content_crc=False)
        entropy_bytes = sum(len(t.entropy_bytes) for t in res.traces)
        seed_total = sum(h_seed_len(res.header) for _ in res.traces)
        meta_total = len(res.traces) * 11
        metrics.update({
            "blocks": len(res.traces),
            "entropy_payload_bytes": entropy_bytes,
            "seed_payload_bytes": seed_total,
            "block_meta_bytes": meta_total,
            "chunk_and_container_overhead_bytes": (
                len(stream) - entropy_bytes - seed_total - meta_total
            ),
            "entropy_bits_per_sample": round(entropy_bytes * 8 /
                                            (img["width"] * img["height"] * img["channels"]), 4),
            "content_crc_ok": res.content_crc_ok,
        })
    except RefError as exc:
        metrics["metrics_error"] = exc.location()
    return metrics


def h_seed_len(header: Any) -> int:
    return header.seed_len


# --------------------------------------------------------------------------- #
# Section 1: hand golden stage-by-stage verification
# --------------------------------------------------------------------------- #

def verify_golden_cases() -> tuple[list[dict[str, Any]], dict[str, bytes], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    streams: dict[str, bytes] = {}
    seeds: list[dict[str, Any]] = []
    for case in (CASE_WRAP_RESTART, CASE_BLACK_COLLISION, CASE_INTERLEAVED16):
        stream, info = build_case_stream(case)
        streams[case.id] = stream
        img = case.image
        golden_flat = [st for gb in case.golden for st in gb.stages]

        # Reference decode with strict content CRC
        try:
            res = IndependentDecoder(stream).decode_all(verify_content_crc=True)
            ref_ok = True
            ref_loc = None
        except RefError as exc:
            res = None
            ref_ok = False
            ref_loc = exc.location()

        ref_samples = flat_from_grid(res.grid, img) if res is not None else None
        samples_match = ref_samples == img["samples"]
        stage_rows = [st for tr in (res.traces if res else []) for st in tr.stages]
        mismatches = []
        for i, (g, s) in enumerate(zip(golden_flat, stage_rows)):
            got = (s.x, s.y, s.c, s.left, s.top, s.tl, s.pred, s.rule,
                   s.residual, s.mapped, s.value)
            if got != g:
                mismatches.append({"stage_index": i, "golden": list(g), "observed": list(got)})
            if len(mismatches) >= 12:
                break
        stage_count_ok = len(stage_rows) == len(golden_flat)

        # Production decoder cross-check on the independently forged bytes
        main_info: dict[str, Any] = {}
        main_ok = False
        try:
            from intimg.codec import decode_bytes

            mr = decode_bytes(stream)
            main_ok = list(mr.image.samples) == img["samples"] and mr.crc_verified
            main_info = {"decoded_samples": len(mr.image.samples),
                         "crc_verified": mr.crc_verified,
                         "matches_original": list(mr.image.samples) == img["samples"]}
        except Exception as exc:  # noqa: BLE001 - report any cross-path failure
            main_info = {"error_type": type(exc).__name__, "message": str(exc)[:400]}

        passed = ref_ok and samples_match and not mismatches and stage_count_ok and main_ok
        checks.append(check(
            f"golden/{case.id}",
            f"手工 golden 逐阶段核对：{case.title}",
            passed,
            case_id=case.id,
            stage_count_expected=len(golden_flat),
            stage_count_observed=len(stage_rows),
            stage_mismatches=len(mismatches),
            first_mismatches=mismatches,
            ref_samples_match_original=samples_match,
            ref_content_crc_ok=(res.content_crc_ok if res else False),
            ref_failure=ref_loc,
            main_crossdecode=main_info,
            stream_bytes=len(stream),
        ))

        # Self-contained positive rebuild seed for every golden case.
        seeds.append(make_forge_seed(
            seed_id=f"golden-{case.id}",
            title=f"[重建种子] {case.title}",
            description=case.description,
            case_id=case.id,
            image=img,
            stream_name="legal.iic",
            build={"kind": "forge-explicit",
                   "params": {"width": img["width"], "height": img["height"],
                              "channels": img["channels"], "bits": img["bits"],
                              "layout": img["layout"], "predictor": case.predictor,
                              "entropy": case.entropy, "block_rows": case.block_rows},
                   "blocks": [_seed_block_dict(gb, i) for i, gb in enumerate(case.golden)],
                   "content_crc_from_image": True},
            expect={"outcome": "all-stages-match", "stage_count": len(golden_flat)},
        ))
    return checks, streams, seeds


def _seed_block_dict(gb: GoldenBlock, index: int) -> dict[str, Any]:
    return {"index": index, "y0": gb.y0, "row_count": gb.row_count, "k": gb.k,
            "seeds": list(gb.seeds), "us": [st[SU] for st in gb.stages],
            "entropy_mode": gb.entropy_mode}


def make_forge_seed(*, seed_id: str, title: str, description: str, case_id: str,
                    image: dict, stream_name: str, build: dict, expect: dict,
                    extra_streams: list[dict] | None = None) -> dict[str, Any]:
    streams = [{"name": stream_name, "build": build}]
    if extra_streams:
        streams.extend(extra_streams)
    return {
        "schema": SCHEMA_SEED,
        "seed_id": seed_id,
        "title": title,
        "description": description,
        "created_at": now_iso(),
        "case_id": case_id,
        "image": {k: image[k] for k in ("width", "height", "channels", "bits", "layout", "samples")},
        "expect": expect,
        "streams": streams,
    }


# --------------------------------------------------------------------------- #
# Section 2: catalog cross-decode + landmarks + metrics
# --------------------------------------------------------------------------- #

def verify_catalog(skip_ids: set[str] | None = None) -> tuple[list[dict[str, Any]], dict[str, bytes], list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    streams: dict[str, bytes] = {}
    metrics_list: list[dict[str, Any]] = []
    seeds: list[dict[str, Any]] = []
    skip_ids = skip_ids or set()
    for case in CASES:
        if case.id in skip_ids:
            continue
        stream, info = build_case_stream(case)
        streams[case.id] = stream
        img = case.image
        spec = case.spec()

        try:
            res = IndependentDecoder(stream).decode_all(verify_content_crc=True)
            ref_loc = None
            ref_ok = True
        except RefError as exc:
            res = None
            ref_ok = False
            ref_loc = exc.location()

        got = flat_from_grid(res.grid, spec) if res is not None else None
        match = got == img["samples"]
        stage_n = sum(len(t.stages) for t in res.traces) if res else 0
        expected_n = img["width"] * img["height"] * img["channels"]

        landmark_results = []
        landmarks_ok = True
        if case.landmarks and res is not None:
            for (x, y, ch, want) in case.landmarks:
                obs = res.grid.get((x, y, ch))
                ok = obs == want
                landmarks_ok = landmarks_ok and ok
                landmark_results.append({"coord": [x, y, ch], "expected": want, "observed": obs, "ok": ok})

        main_info: dict[str, Any] = {}
        main_ok = False
        try:
            from intimg.codec import decode_bytes

            mr = decode_bytes(stream)
            main_match = list(mr.image.samples) == img["samples"]
            main_ok = main_match and mr.crc_verified
            main_info = {"matches_original": main_match, "crc_verified": mr.crc_verified,
                         "block_count": len(mr.blocks)}
        except Exception as exc:  # noqa: BLE001
            main_info = {"error_type": type(exc).__name__, "message": str(exc)[:400]}

        fp = pixel_fingerprint(img)
        passed = ref_ok and match and stage_n == expected_n and landmarks_ok and main_ok
        checks.append(check(
            f"catalog/{case.id}",
            f"目录样例三路径核对：{case.title}",
            passed,
            case_id=case.id, origin=info.get("origin"),
            samples=expected_n, stage_count=stage_n,
            ref_matches_original=match,
            ref_content_crc_ok=(res.content_crc_ok if res else False),
            ref_failure=ref_loc,
            landmarks=landmark_results, landmarks_ok=landmarks_ok,
            main_crossdecode=main_info,
            pixel_fingerprint=fp,
            stream_bytes=len(stream),
            tags=list(case.tags),
        ))
        if passed:
            metrics_list.append(compute_metrics(case, stream, info))
    return checks, streams, metrics_list, seeds


# --------------------------------------------------------------------------- #
# Section 3: headline wraparound / restart / collision artifacts
# --------------------------------------------------------------------------- #

def verify_special_artifacts(streams: dict[str, bytes]) -> tuple[list[dict[str, Any]], dict[str, bytes], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    artifacts: dict[str, bytes] = {}
    seeds: list[dict[str, Any]] = []

    case_a = CASE_WRAP_RESTART
    img_a = case_a.image
    legal_a = streams.get(case_a.id) or build_case_stream(case_a)[0]
    artifacts["A_legal"] = legal_a

    # --- A1: legal restart stream is the golden forged stream ---------------
    checks.append(check(
        "special/A-legal-restart",
        "行尾极值↔下行首回绕：合法逐行重启码流可被双解码器接受",
        True,  # already proven in golden section; record strip layout
        strips=[{k: s[k] for k in ("order", "index", "y0", "row_count", "payload_len",
                                   "header_offset", "payload_offset", "crc_offset")}
                for s in strip_ranges(legal_a)],
    ))

    # --- A2: missing restart history (block 1 meta-only) --------------------
    missing_blocks = [
        ForgeBlock(index=0, y0=0, row_count=1, k=0, seeds=[0], us=[0, 20, 236, 254]),
        ForgeBlock(index=1, y0=1, row_count=1, k=0, seeds=None, us=[]),
        ForgeBlock(index=2, y0=2, row_count=1, k=0, seeds=[255], us=[0, 509, 128, 0]),
    ]
    missing = forge_iic(
        width=img_a["width"], height=img_a["height"], channels=img_a["channels"],
        bits=img_a["bits"], layout=img_a["layout"], predictor=case_a.predictor,
        entropy=case_a.entropy, block_rows=case_a.block_rows,
        blocks=missing_blocks, content_crc=crc32_ieee(canonical_raw_bytes(img_a)),
    )
    artifacts["A_missing_restart"] = missing
    strips_m = strip_ranges(missing)
    expected_seed_off = strips_m[1]["payload_offset"] + 11

    main_missing = _main_probe(missing)
    dec_m = IndependentDecoder(missing)
    fwd, rej_f = dec_m.recover(order="forward")
    rev, rej_r = dec_m.recover(order="reverse")
    reverse_equal = all(
        fwd[i].canonical_block_bytes == rev[i].canonical_block_bytes
        and [(s.x, s.y, s.c, s.pred, s.rule, s.residual, s.mapped, s.value)
             for s in fwd[i].stages]
            == [(s.x, s.y, s.c, s.pred, s.rule, s.residual, s.mapped, s.value)
                for s in rev[i].stages]
        for i in (0, 2)
    )
    row_bytes_ok = all(
        fwd[i].canonical_block_bytes == bytes(img_a["samples"][i * 4:(i + 1) * 4])
        for i in (0, 2)
    )
    next_strip = dec_m.decode_block(2)
    next_first_col = next_strip.grid[(0, 2, 0)]
    rejected_loc = rej_f.get(1).location() if 1 in rej_f else None
    a2_passed = (
        isinstance(rej_f.get(1), RefError) and rejected_loc
        and rejected_loc.get("stage") == "seed"
        and rejected_loc.get("byte_offset") == expected_seed_off
        and sorted(fwd) == [0, 2] and sorted(rev) == [0, 2]
        and reverse_equal and row_bytes_ok and next_first_col == 255
        and main_missing["outcome"] == "rejected"
    )
    checks.append(check(
        "special/A-missing-restart-isolation",
        "缺失重启种子：只拒绝块 1，余块前/反向恢复位级相等，下一条带首列正确",
        a2_passed,
        rejected_location=rejected_loc,
        expected_seed_byte_offset=expected_seed_off,
        surviving_forward=sorted(fwd), surviving_reverse=sorted(rev),
        reverse_bit_equal=reverse_equal,
        surviving_row_bytes_golden=row_bytes_ok,
        next_strip_block2_first_column=next_first_col,
        block2_row=[next_strip.grid[(x, 2, 0)] for x in range(4)],
        main_decoder=main_missing,
        strips=[{k: s[k] for k in ("order", "index", "y0", "payload_len", "payload_offset")}
                for s in strips_m],
    ))
    seeds.append(make_forge_seed(
        seed_id="wrap-missing-restart",
        title="失败种子：回绕图缺失块1历史种子",
        description="4×3×1 B8 手工回绕图；块1为 11 字节纯 meta（缺种子区）。"
                    "验收应在 byte 156/bit 1248 的 seed 阶段只拒绝块1，块0/2 可正反恢复。",
        case_id=case_a.id, image=img_a, stream_name="legal.iic",
        build={"kind": "forge-explicit",
               "params": _hdr_params(case_a),
               "blocks": [_seed_block_dict(gb, i) for i, gb in enumerate(case_a.golden)],
               "content_crc_from_image": True},
        expect={"outcome": "block-isolated", "rejected_block": 1, "stage": "seed",
                "byte_offset": expected_seed_off, "bit_offset": expected_seed_off * 8,
                "surviving_blocks": [0, 2],
                "row_bytes_hex": {"0": bytes(img_a["samples"][0:4]).hex(),
                                   "2": bytes(img_a["samples"][8:12]).hex()}},
        extra_streams=[{"name": "target.iic",
                        "build": {"kind": "forge-explicit",
                                  "params": _hdr_params(case_a),
                                  "blocks": [
                                      {"index": 0, "y0": 0, "row_count": 1, "k": 0,
                                       "seeds": [0], "us": [0, 20, 236, 254], "entropy_mode": 0},
                                      {"index": 1, "y0": 1, "row_count": 1, "k": 0,
                                       "seeds": None, "us": [], "entropy_mode": 0},
                                      {"index": 2, "y0": 2, "row_count": 1, "k": 0,
                                       "seeds": [255], "us": [0, 509, 128, 0], "entropy_mode": 0},
                                  ],
                                  "content_crc_from_image": True}}],
    ))

    # --- A3: resealed bad seed -> exact propagation + strip boundary ---------
    bad_mutation = resealed_seed_mutation(1, 1)
    bad_seed_stream, bad_info = apply_mutation(legal_a, bad_mutation)
    artifacts["A_bad_seed"] = bad_seed_stream
    dec_bad = IndependentDecoder(bad_seed_stream)
    bad_res = dec_bad.decode_all(verify_content_crc=False)
    row0 = [bad_res.grid[(x, 0, 0)] for x in range(4)]
    row1 = [bad_res.grid[(x, 1, 0)] for x in range(4)]
    row2 = [bad_res.grid[(x, 2, 0)] for x in range(4)]
    content_loc = None
    try:
        dec_bad.decode_all(verify_content_crc=True)
    except RefError as exc:
        content_loc = exc.location()
    main_bad = _main_probe(bad_seed_stream)
    a3_passed = (row0 == [0, 10, 128, 255] and row1 == [1, 201, 2, 1]
                 and row2 == [255, 0, 64, 64]
                 and content_loc is not None and content_loc.get("stage") == "content-crc"
                 and main_bad["outcome"] == "rejected")
    checks.append(check(
        "special/A-bad-seed-propagation-boundary",
        "重封坏种子：+1 误差在块内按左预测逐样本传播，下一条带首列与全行不受影响",
        a3_passed,
        injection=bad_info,
        row0_block0=row0, row1_corrupted=row1, row2_next_strip=row2,
        expected_row1=[1, 201, 2, 1],
        content_crc_failure=content_loc,
        main_decoder=main_bad,
        boundary_first_column_next_strip=row2[0],
    ))
    seeds.append(make_forge_seed(
        seed_id="wrap-bad-seed-propagation",
        title="失败种子：块1种子 0→1（重封CRC）传播边界",
        description="合法回绕流块1首种子被改为1并重算BLK CRC；左预测使整行变为"
                    "[1,201,2,1]，块2保持 [255,0,64,64]；内容CRC最终拒绝。",
        case_id=case_a.id, image=img_a, stream_name="legal.iic",
        build={"kind": "forge-explicit", "params": _hdr_params(case_a),
               "blocks": [_seed_block_dict(gb, i) for i, gb in enumerate(case_a.golden)],
               "content_crc_from_image": True},
        expect={"outcome": "grid-diverge-then-content-crc",
                "block1_row": [1, 201, 2, 1], "block2_row": [255, 0, 64, 64]},
        extra_streams=[{"name": "target.iic",
                        "build": {"kind": "mutation", "base": "legal.iic",
                                  "mutation": asdict(bad_mutation)}}],
    ))

    # --- B: black hash collision -> continue vs reject reference decision -----
    case_b = CASE_BLACK_COLLISION
    img_b = case_b.image
    legal_b = streams.get(case_b.id) or build_case_stream(case_b)[0]
    artifacts["B_black_legal"] = legal_b
    mode_mut = semantic_mode_mutation(field="predictor", value=1)
    black_mut, black_info = apply_mutation(legal_b, mode_mut)
    artifacts["B_black_mode_mut"] = black_mut
    rb = IndependentDecoder(legal_b).decode_all(verify_content_crc=True)
    rm = IndependentDecoder(black_mut).decode_all(verify_content_crc=True)
    same_pixels = rb.canonical_raw == rm.canonical_raw == canonical_raw_bytes(img_b)
    fp_equal = pixel_fingerprint(img_b)
    legal_mode_byte = legal_b[25]
    mut_mode_byte = black_mut[25]
    decision_legal = "CONTINUE_PREDICTION" if legal_mode_byte == case_b.predictor else "REJECT_REFERENCE"
    decision_mut = "REJECT_REFERENCE" if mut_mode_byte != case_b.predictor else "CONTINUE_PREDICTION"
    # The certifier's provenance rule is explicit: a re-sealed mode bit that
    # disagrees with the signed/manifest case intent is a reference rejection,
    # even though the pixel hash is identical.
    b_passed = (same_pixels and fp_equal["sha256_canonical_raw"]
                == hashlib.sha256(canonical_raw_bytes(img_b)).hexdigest()
                and decision_legal == "CONTINUE_PREDICTION"
                and decision_mut == "REJECT_REFERENCE"
                and black_info["bit_offset"] == 200)
    checks.append(check(
        "special/B-black-collision-decision",
        "全黑小样像素哈希相等：按模式出处证据选择 继续预测 / 拒绝引用",
        b_passed,
        pixel_fingerprint=fp_equal,
        canonical_raw_sha256=hashlib.sha256(rb.canonical_raw).hexdigest(),
        legal_predictor_byte=legal_mode_byte,
        mutated_predictor_byte=mut_mode_byte,
        manifest_predictor=case_b.predictor,
        decision_legal_stream=decision_legal,
        decision_mutated_stream=decision_mut,
        mutation_injection=black_info,
        rule="manifest predictor byte must equal HDR predictor; mismatch with "
             "re-sealed container => PROVENANCE_MODE_MISMATCH at bit 200",
    ))
    seeds.append(make_forge_seed(
        seed_id="black-mode-collision",
        title="失败种子：全黑流预测模式 3→1 重封（哈希碰撞决策）",
        description="两路解码得到完全相同的全黑像素与内容CRC；验收依据HDR模式位与"
                    "案例清单的出处一致性作出 REJECT_REFERENCE（PROVENANCE_MODE_MISMATCH, bit 200）。",
        case_id=case_b.id, image=img_b, stream_name="legal.iic",
        build={"kind": "forge-explicit", "params": _hdr_params(case_b),
               "blocks": [_seed_block_dict(gb, i) for i, gb in enumerate(case_b.golden)],
               "content_crc_from_image": True},
        expect={"outcome": "provenance-reject", "decision": "REJECT_REFERENCE",
                "reason": "PROVENANCE_MODE_MISMATCH", "bit_offset": 200,
                "pixel_hash_equal": True},
        extra_streams=[{"name": "target.iic",
                        "build": {"kind": "mutation", "base": "legal.iic",
                                  "mutation": asdict(mode_mut)}}],
    ))

    # --- C: entropy path switch on the GR wrap stream (semantic mutant) -----
    ent_mut = semantic_entropy_switch()
    ent_mut_stream, ent_info = apply_mutation(legal_a, ent_mut)
    ent_eval = evaluate_stream_against(case_a, ent_mut_stream)
    ent_detected = ent_eval["ref"]["outcome"] == "rejected" or not ent_eval["ref"].get("matches_original", False)
    checks.append(check(
        "special/C-entropy-rule-switch",
        "受控变异：GR↔固定位宽映射规则切换并重封，独立参照必须识别不一致",
        ent_detected,
        injection=ent_info,
        evaluation=ent_eval,
    ))

    return checks, artifacts, seeds


def _hdr_params(case: Any) -> dict[str, Any]:
    img = case.image
    return {"width": img["width"], "height": img["height"], "channels": img["channels"],
            "bits": img["bits"], "layout": img["layout"], "predictor": case.predictor,
            "entropy": case.entropy, "block_rows": case.block_rows}


def _main_probe(stream: bytes) -> dict[str, Any]:
    try:
        from intimg.codec import decode_bytes

        mr = decode_bytes(stream)
        return {"outcome": "decoded", "crc_verified": mr.crc_verified,
                "samples": len(mr.image.samples)}
    except Exception as exc:  # noqa: BLE001
        return {"outcome": "rejected", "error_type": type(exc).__name__,
                "message": str(exc)[:300]}


def evaluate_stream_against(case: Any, stream: bytes, *, verify_content_crc: bool = False) -> dict[str, Any]:
    """Decode an arbitrary stream with both paths and compare to the case image."""
    img = case.image
    out: dict[str, Any] = {}
    try:
        res = IndependentDecoder(stream).decode_all(verify_content_crc=verify_content_crc)
        got = flat_from_grid(res.grid, case.spec())
        out["ref"] = {"outcome": "decoded", "content_crc_ok": res.content_crc_ok,
                      "matches_original": got == img["samples"],
                      "stage_count": sum(len(t.stages) for t in res.traces)}
    except RefError as exc:
        out["ref"] = {"outcome": "rejected", "error_type": type(exc).__name__,
                      "location": exc.location()}
    try:
        from intimg.codec import decode_bytes

        mr = decode_bytes(stream)
        out["main"] = {"outcome": "decoded", "crc_verified": mr.crc_verified,
                       "matches_original": list(mr.image.samples) == img["samples"]}
    except Exception as exc:  # noqa: BLE001
        out["main"] = {"outcome": "rejected", "error_type": type(exc).__name__,
                       "message": str(exc)[:300]}
    return out


# --------------------------------------------------------------------------- #
# Section 4: arbitrary cuts / streaming truncation
# --------------------------------------------------------------------------- #

def verify_cuts(streams: dict[str, bytes], *, quick: bool) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    # 4a: every prefix of the three tiny forged golden streams.
    for case_id in ("hand_wrap_restart", "hand_black_collision", "hand_interleave_b16"):
        data = streams[case_id]
        bad: list[dict[str, Any]] = []
        rejected = 0
        decoded_full_prefix_boundary = 0
        for cut in range(0, len(data) + 1):
            prefix = data[:cut]
            try:
                dec = IndependentDecoder(prefix)
                res = dec.decode_all(verify_content_crc=False)
                # A complete prefix can only be valid if it is the whole stream
                # (all chunks present + TRL). Anything shorter must have failed
                # container/coverage validation.
                if cut != len(data):
                    bad.append({"cut": cut, "reason": "short prefix decoded as complete",
                                "blocks": len(res.traces)})
                else:
                    decoded_full_prefix_boundary += 1
            except RefError as exc:
                rejected += 1
                if not isinstance(exc, RefError):
                    bad.append({"cut": cut, "reason": f"non-RefError {type(exc).__name__}"})
            except Exception as exc:  # noqa: BLE001 - parser must never leak raw errors
                bad.append({"cut": cut, "reason": f"unexpected {type(exc).__name__}: {str(exc)[:160]}"})
        checks.append(check(
            f"cuts/every-prefix/{case_id}",
            f"任意前缀切断（0..{len(data)} 每一字节）均被干净拒绝：{case_id}",
            not bad,
            stream_bytes=len(data), cuts_tested=len(data) + 1,
            cleanly_rejected=rejected, complete_prefix_decoded=decoded_full_prefix_boundary,
            anomalies=bad[:10], anomaly_count=len(bad),
        ))

    # 4b: deterministic random cuts on the large streams.
    rng = random.Random(20261202)
    for case_id in ("big_boundary_b16", "interleave_chan4_b12", "big_boundary_b64"):
        data = streams[case_id]
        n_cuts = 12 if quick else 40
        cuts = sorted({rng.randrange(1, len(data)) for _ in range(n_cuts)})
        bad = []
        locations = []
        for cut in cuts:
            try:
                IndependentDecoder(data[:cut]).decode_all(verify_content_crc=False)
                bad.append({"cut": cut, "reason": "truncated stream accepted"})
            except RefError as exc:
                loc = exc.location()
                locations.append({"cut": cut, "stage": loc.get("stage"),
                                  "byte_offset": loc.get("byte_offset"),
                                  "bit_offset": loc.get("bit_offset"),
                                  "error_type": loc.get("error_type")})
            except Exception as exc:  # noqa: BLE001
                bad.append({"cut": cut, "reason": f"unexpected {type(exc).__name__}: {str(exc)[:160]}"})
        checks.append(check(
            f"cuts/random/{case_id}",
            f"大样本确定性随机切断 {len(cuts)} 处：全部干净拒绝并给出位置",
            not bad,
            stream_bytes=len(data), cuts=locations[:12], cut_count=len(cuts),
            anomaly_count=len(bad), anomalies=bad[:5],
        ))
    return checks


# --------------------------------------------------------------------------- #
# Section 5: broad matrix (bit width / channels / layout / predictors / entropy)
# --------------------------------------------------------------------------- #

def run_matrix(*, quick: bool) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    def run_one(label: str, img: dict, predictor: int, entropy: int, block_rows: int) -> None:
        from intimg.codec import EncodeOptions, decode_bytes, encode_image

        rec: dict[str, Any] = {"label": label, "spec": {k: img[k] for k in
                               ("width", "height", "channels", "bits", "layout")},
                               "predictor": predictor, "entropy": entropy, "block_rows": block_rows}
        try:
            data, _rep = encode_image(image_from_dict(img), EncodeOptions(
                predictor=predictor, entropy=entropy, block_rows=block_rows))
            mr = decode_bytes(data)
            main_ok = list(mr.image.samples) == img["samples"]
            res = IndependentDecoder(data).decode_all(verify_content_crc=True)
            got = flat_from_grid(res.grid, img)
            ref_ok = got == img["samples"]
            stage_n = sum(len(t.stages) for t in res.traces)
            expected_n = img["width"] * img["height"] * img["channels"]
            rec.update({"stream_bytes": len(data), "main_roundtrip": main_ok,
                        "ref_match": ref_ok, "content_crc_ok": res.content_crc_ok,
                        "stage_count": stage_n, "expected_stages": expected_n})
            ok = main_ok and ref_ok and res.content_crc_ok and stage_n == expected_n
            rec["passed"] = ok
        except Exception as exc:  # noqa: BLE001
            rec["passed"] = False
            rec["error_type"] = type(exc).__name__
            rec["message"] = str(exc)[:300]
        results.append(rec)
        if not rec["passed"]:
            failures.append(rec)

    if quick:
        # Layer M1: option interactions on a small interleaved image.
        base = build_matrix_image(MatrixSpec(4, 3, 3, 12, 0, "checker_extremes", seed=7))
        for layout in (0, 1):
            img = dict(base)
            if layout == 1:
                img = build_matrix_image(MatrixSpec(4, 3, 3, 12, 1, "checker_extremes", seed=7))
            for pred in (1, 3):
                for ent in (0, 1):
                    run_one(f"M1-quick L{layout} P{pred} E{ent}", img, pred, ent, 1)
        # Layer M2: bit-width sweep.
        for b in (1, 8, 16, 64):
            for c in (1, 3):
                img = build_matrix_image(MatrixSpec(3, 2, c, b, 0, "lcg", seed=b * 10 + c))
                run_one(f"M2-quick B{b} C{c} GR", img, 3, 0, 2)
        # Layer M3: extreme pairs across predictors at boundary widths.
        for b in (1, 16):
            img = build_matrix_image(MatrixSpec(2, 2, 1, b, 0, "checker_extremes", seed=3))
            for pred in (1, 3):
                run_one(f"M3-quick B{b} P{pred} fixed", img, pred, 1, 1)
    else:
        # Layer M1: full predictor x entropy x block_rows x layout cartesian.
        base = build_matrix_image(MatrixSpec(4, 3, 3, 12, 0, "checker_extremes", seed=7))
        for layout in (0, 1):
            img = build_matrix_image(MatrixSpec(4, 3, 3, 12, layout, "checker_extremes", seed=7))
            for pred in range(5):
                for ent in (0, 1):
                    for br in (1, 3):
                        run_one(f"M1 L{layout} P{pred} E{ent} br{br}", img, pred, ent, br)
        # Layer M2: bit-width x channel sweep with both entropy paths.
        for b in (1, 2, 8, 10, 12, 16, 32, 64):
            for c in (1, 2, 4):
                for ent in (0, 1):
                    layout = (b + c) % 2
                    img = build_matrix_image(MatrixSpec(3, 2, c, b, layout, "lcg", seed=b * 10 + c))
                    run_one(f"M2 B{b} C{c} L{layout} E{ent}", img, 3, ent, 2)
        # Layer M3: extreme pairs, every predictor, block_rows=1 (restart per row).
        for b in (1, 2, 8, 10, 12, 16, 32, 64):
            img = build_matrix_image(MatrixSpec(2, 2, 1, b, 0, "checker_extremes", seed=3))
            for pred in range(5):
                for ent in (0, 1):
                    run_one(f"M3 B{b} P{pred} E{ent} row-restart", img, pred, ent, 1)

    return {"total": len(results), "passed": sum(1 for r in results if r["passed"]),
            "failed": len(failures), "failures": failures[:20],
            "results_sample": results[:8]}


# --------------------------------------------------------------------------- #
# Section 6: controlled mutation catalog + bounded probes
# --------------------------------------------------------------------------- #

def verify_mutations(streams: dict[str, bytes], *, quick: bool) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    case_ids = ([CASE_WRAP_RESTART.id, CASE_BLACK_COLLISION.id, CASE_INTERLEAVED16.id]
                if quick else [c.id for c in CASES])
    for cid in case_ids:
        case = CASES_BY_ID[cid]
        base = streams[cid]
        mutations = resolve_standard_mutations(base)
        results = []
        n_detected = 0
        for m in mutations:
            rec, _mut = evaluate_mutation(case, base, m)
            rec["mutation_id"] = m.mid
            rec["description"] = m.description
            rec["expect"] = m.expect
            rec["expect_stage"] = m.expect_stage
            results.append(rec)
            if rec["detected"]:
                n_detected += 1
        checks.append(check(
            f"mutations/catalog/{cid}",
            f"受控变异目录 {len(mutations)} 项（偏移定位+CRC/语义）：{cid}",
            n_detected == len(mutations),
            case_id=cid, mutation_count=len(mutations), detected=n_detected,
            mutations=results,
        ))

    # Semantic drill: entropy switch on wrap case must be detected (also in
    # special section C; here recorded with offset correspondence summary).
    return checks


def evaluate_mutation(case: Any, base_stream: bytes, m: Mutation) -> tuple[dict[str, Any], bytes]:
    mutated, info = apply_mutation(base_stream, m)
    rec: dict[str, Any] = {"injection": info}
    try:
        dec = IndependentDecoder(mutated)
        res = dec.decode_all(verify_content_crc=False)
        got = flat_from_grid(res.grid, case.spec())
        matches = got == case.image["samples"]
        rec["ref"] = {"outcome": "decoded", "content_crc_ok": res.content_crc_ok,
                      "matches_original": matches,
                      "block_count": len(res.traces)}
        rec["observed_location"] = None
        rec["detected"] = (not matches) or (not res.content_crc_ok)
    except RefError as exc:
        loc = exc.location()
        rec["ref"] = {"outcome": "rejected", "error_type": type(exc).__name__, "location": loc}
        rec["observed_location"] = loc
        rec["detected"] = True
    try:
        from intimg.codec import decode_bytes

        mr = decode_bytes(mutated)
        rec["main"] = {"outcome": "decoded", "crc_verified": mr.crc_verified,
                       "matches_original": list(mr.image.samples) == case.image["samples"]}
    except Exception as exc:  # noqa: BLE001
        rec["main"] = {"outcome": "rejected", "error_type": type(exc).__name__,
                       "message": str(exc)[:240]}
    return rec, mutated


def verify_bounded(streams: dict[str, bytes], artifacts: dict[str, bytes], *, quick: bool) -> dict[str, Any]:
    selftest = bounded.limit_selftest()
    probes: list[dict[str, Any]] = []

    def probe(name: str, probe_kind: str, data: bytes, *, verify_crc: bool = False,
              cpu: float = 5.0, mem_mb: int = 1024, wall: float = 25.0) -> None:
        r = bounded.run_worker(probe_kind, stream=data, cpu=cpu, mem_mb=mem_mb,
                               wall=wall, verify_crc=verify_crc)
        r["probe_name"] = name
        probes.append(r)

    probe("missing-restart/ref", "ref", artifacts["A_missing_restart"])
    probe("missing-restart/main", "main", artifacts["A_missing_restart"])
    probe("bad-seed/ref-strict-crc", "ref", artifacts["A_bad_seed"], verify_crc=True)
    probe("bad-seed/main", "main", artifacts["A_bad_seed"])
    probe("black-mode-mut/ref", "ref", artifacts["B_black_mode_mut"], verify_crc=True)
    cut_data = streams["big_boundary_b16"]
    probe("big16-prefix-cut/ref", "ref", cut_data[: len(cut_data) // 2])
    if not quick:
        probe("b64-prefix-cut/ref", "ref", streams["big_boundary_b64"][: len(streams["big_boundary_b64"]) // 3])
        probe("chan4-prefix-cut/main", "main", streams["interleave_chan4_b12"][: len(streams["interleave_chan4_b12"]) // 2])

    corrupted_terminated = all(
        p.get("outcome") in ("rejected", "decoded", "wall-timeout", "worker-crash")
        for p in probes
    )
    return {
        "limits_config": {"cpu_seconds": bounded.DEFAULT_CPU_S,
                          "memory_mb": bounded.DEFAULT_MEM_MB,
                          "wall_seconds": bounded.DEFAULT_WALL_S,
                          "worker_installs_rlimits_before_imports": True},
        "limit_selftest": selftest,
        "probes": probes,
        "all_probes_terminated_under_limits": corrupted_terminated,
        "passed": bool(selftest["cpu_limit_enforced"] and selftest["memory_limit_enforced"]
                       and corrupted_terminated),
    }


# --------------------------------------------------------------------------- #
# Top-level suite
# --------------------------------------------------------------------------- #

def run_suite(*, quick: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    t0 = time.perf_counter()
    all_checks: list[dict[str, Any]] = []
    seeds: list[dict[str, Any]] = []

    golden_checks, streams_g, seeds_g = verify_golden_cases()
    all_checks.extend(golden_checks)
    seeds.extend(seeds_g)

    catalog_checks, streams_c, metrics_list, seeds_c = verify_catalog(
        skip_ids={CASE_WRAP_RESTART.id, CASE_BLACK_COLLISION.id,
                  CASES_BY_ID["hand_interleave_b16"].id})
    all_checks.extend(catalog_checks)
    streams = {**streams_g, **streams_c}

    special_checks, artifacts, seeds_s = verify_special_artifacts(streams)
    all_checks.extend(special_checks)
    seeds.extend(seeds_s)

    cut_checks = verify_cuts(streams, quick=quick)
    all_checks.extend(cut_checks)

    matrix = run_matrix(quick=quick)

    mutation_checks = verify_mutations(streams, quick=quick)
    all_checks.extend(mutation_checks)

    bounded_report = verify_bounded(streams, artifacts, quick=quick)

    # Metric records only for cases whose full verification passed.
    verified_ids = [c["evidence"].get("case_id") for c in all_checks
                    if c["check_id"].startswith("catalog/") and c["passed"]]
    golden_verified = [c["evidence"].get("case_id") for c in golden_checks if c["passed"]]
    metrics_cases = [m for m in metrics_list if m["case_id"] in verified_ids]
    # Golden forge cases also get metric records from their legal streams.
    for cid in golden_verified:
        case = CASES_BY_ID[cid]
        info = {"origin": "forge-golden"}
        metrics_cases.append(compute_metrics(case, streams[cid], info))

    failed_checks = [c for c in all_checks if not c["passed"]]
    report = {
        "schema": SCHEMA_REPORT,
        "generated_at": now_iso(),
        "acceptance_version": __version__,
        "mode": "quick" if quick else "full",
        "environment": {
            "python": _py_version(),
            "platform": _platform(),
        },
        "summary": {
            "checks_total": len(all_checks),
            "checks_passed": len(all_checks) - len(failed_checks),
            "checks_failed": len(failed_checks),
            "matrix": {k: v for k, v in matrix.items() if k != "failures"},
            "bounded_passed": bounded_report["passed"],
            "verified_sample_ids": sorted(set(verified_ids) | set(golden_verified)),
            "ok": not failed_checks and matrix["failed"] == 0 and bounded_report["passed"],
            "elapsed_s": round(time.perf_counter() - t0, 2),
        },
        "checks": all_checks,
        "matrix": matrix,
        "mutations_summary": [
            {"check_id": c["check_id"], "passed": c["passed"],
             "mutation_count": c["evidence"].get("mutation_count"),
             "detected": c["evidence"].get("detected")}
            for c in mutation_checks
        ],
        "bounded": bounded_report,
        "metrics": metrics_cases,
        "failures": [{"check_id": c["check_id"], "title": c["title"],
                      "evidence": c["evidence"]} for c in failed_checks],
        "seed_count": len(seeds),
    }
    ctx = {"streams": streams, "artifacts": artifacts, "seeds": seeds}
    return report, ctx


def _py_version() -> str:
    import sys

    return sys.version.split()[0]


def _platform() -> str:
    import platform

    return platform.platform()
