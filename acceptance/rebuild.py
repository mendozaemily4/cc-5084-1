"""Rebuild the original image and compressed streams from one acceptance seed.

A seed is a single JSON document (schema ``iic-acceptance-seed/1``) that
carries the original image samples and declarative stream-build descriptors
(hand golden block tables, explicit forged blocks, main-encode options, or
controlled mutations of another rebuilt stream). This module is the
"single failure seed reproduces the image and the compressed stream" deliverable.

CLI::

    python3 -m acceptance.rebuild reports/acceptance/bundles/wrap-missing-restart
    python3 -m acceptance.rebuild seed.json --out /tmp/rebuilt
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .fixtures import canonical_raw_bytes
from .forge import ForgeBlock, crc32_ieee, forge_iic
from .mutate import Mutation, apply_mutation
from .reference import IndependentDecoder, RefError

SEED_SCHEMA = "iic-acceptance-seed/1"


def load_seed(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if p.is_dir():
        p = p / "seed.json"
    with p.open("r", encoding="utf-8") as fh:
        seed = json.load(fh)
    if seed.get("schema") != SEED_SCHEMA:
        raise ValueError(f"not an acceptance seed (schema={seed.get('schema')!r})")
    return seed


def _build_forge(spec: dict[str, Any], image: dict[str, Any]) -> bytes:
    params = spec["params"]
    blocks = [
        ForgeBlock(
            index=b["index"], y0=b["y0"], row_count=b["row_count"], k=b.get("k", 0),
            seeds=b.get("seeds"), us=list(b.get("us", [])),
            entropy_mode=b.get("entropy_mode", 0),
        )
        for b in spec["blocks"]
    ]
    if spec.get("content_crc_from_image", False):
        content_crc = crc32_ieee(canonical_raw_bytes(image))
    else:
        content_crc = int(spec["content_crc"])
    return forge_iic(
        width=params["width"], height=params["height"], channels=params["channels"],
        bits=params["bits"], layout=params["layout"], predictor=params["predictor"],
        entropy=params["entropy"], block_rows=params["block_rows"],
        blocks=blocks, content_crc=content_crc,
    )


def _build_main_encode(spec: dict[str, Any], image: dict[str, Any]) -> bytes:
    from intimg.codec import EncodeOptions, encode_image
    from intimg.model import Image

    img = Image(width=image["width"], height=image["height"], channels=image["channels"],
                bits=image["bits"], layout=image.get("layout", 0),
                samples=list(image["samples"]))
    opts = spec.get("options", {})
    data, _report = encode_image(img, EncodeOptions(
        predictor=opts.get("predictor", 3), entropy=opts.get("entropy", 0),
        block_rows=opts.get("block_rows", 8),
    ))
    return data


def rebuild_seed(seed: dict[str, Any]) -> dict[str, bytes]:
    """Reconstruct every file named by the seed; returns ``name -> bytes``."""
    if seed.get("schema") != SEED_SCHEMA:
        raise ValueError(f"bad seed schema {seed.get('schema')!r}")
    image = seed["image"]
    files: dict[str, bytes] = {
        "original.json": json.dumps(image, ensure_ascii=False, indent=2).encode("utf-8"),
        "original.raw": canonical_raw_bytes(image),
    }
    for stream_entry in seed.get("streams", []):
        name = stream_entry["name"]
        spec = stream_entry["build"]
        kind = spec["kind"]
        if kind == "forge-explicit":
            files[name] = _build_forge(spec, image)
        elif kind == "main-encode":
            files[name] = _build_main_encode(spec, image)
        elif kind == "mutation":
            base_name = spec["base"]
            if base_name not in files:
                raise KeyError(f"mutation {name} references unbuilt base {base_name!r}")
            mutation = Mutation(**spec["mutation"])
            mutated, _info = apply_mutation(files[base_name], mutation)
            files[name] = mutated
        else:
            raise ValueError(f"unknown seed build kind {kind!r}")
    return files


def analyze_seed(seed: dict[str, Any], files: dict[str, bytes]) -> dict[str, Any]:
    """Decode the seed's target stream with the independent reference and
    check the declarative expectations."""
    image = seed["image"]
    target_name = "target.iic" if "target.iic" in files else (
        "legal.iic" if "legal.iic" in files else next(
            (n for n in files if n.endswith(".iic")), None))
    result: dict[str, Any] = {"seed_id": seed.get("seed_id"), "target": target_name,
                              "expect": seed.get("expect", {})}
    if target_name is None:
        result["outcome"] = "no-stream"
        return result

    data = files[target_name]
    result["stream_bytes"] = len(data)
    try:
        res = IndependentDecoder(data).decode_all(verify_content_crc=True)
        got = []
        w, h, c = image["width"], image["height"], image["channels"]
        if image.get("layout", 0) == 0:
            for y in range(h):
                for x in range(w):
                    for ch in range(c):
                        got.append(res.grid[(x, y, ch)])
        else:
            for ch in range(c):
                for y in range(h):
                    for x in range(w):
                        got.append(res.grid[(x, y, ch)])
        result["decode"] = {"outcome": "decoded", "content_crc_ok": res.content_crc_ok,
                            "samples_match_original": got == image["samples"],
                            "blocks": len(res.traces)}
    except RefError as exc:
        result["decode"] = {"outcome": "rejected", "error_type": type(exc).__name__,
                            "location": exc.location()}

    # Block-index recovery view (the seed's headline capability).
    try:
        dec = IndependentDecoder(data)
        forward, rejected = dec.recover(order="forward")
        reverse, _rej_r = dec.recover(order="reverse")
        result["recovery"] = {
            "forward_blocks": sorted(forward),
            "reverse_blocks": sorted(reverse),
            "rejected": {str(k): v.location() for k, v in rejected.items()},
            "reverse_bit_equal": all(
                forward[i].canonical_block_bytes == reverse[i].canonical_block_bytes
                for i in forward if i in reverse),
            "block_row_hex": {str(i): t.canonical_block_bytes.hex()
                              for i, t in sorted(forward.items())},
        }
    except RefError as exc:
        result["recovery"] = {"container_rejected": exc.location()}

    result["expect_matches"] = _check_expect(seed.get("expect", {}), result)
    return result


def _check_expect(expect: dict[str, Any], result: dict[str, Any]) -> dict[str, bool]:
    checks: dict[str, bool] = {}
    dec = result.get("decode", {})
    rec = result.get("recovery", {})
    if "outcome" in expect:
        wanted = expect["outcome"]
        if wanted in ("block-isolated",):
            rej = rec.get("rejected", {})
            bid = str(expect.get("rejected_block", 1))
            loc = rej.get(bid, {})
            checks["rejected_block"] = bid in rej
            checks["reject_stage"] = loc.get("stage") == expect.get("stage")
            if "byte_offset" in expect:
                checks["byte_offset"] = loc.get("byte_offset") == expect["byte_offset"]
            if "bit_offset" in expect:
                checks["bit_offset"] = loc.get("bit_offset") == expect["bit_offset"]
            checks["surviving_blocks"] = rec.get("forward_blocks") == expect.get("surviving_blocks")
            checks["reverse_bit_equal"] = bool(rec.get("reverse_bit_equal"))
            for row_idx, hex_want in expect.get("row_bytes_hex", {}).items():
                checks[f"row_bytes_{row_idx}"] = rec.get("block_row_hex", {}).get(row_idx) == hex_want
        elif wanted == "all-stages-match":
            checks["decoded_and_matches"] = (dec.get("outcome") == "decoded"
                                             and dec.get("samples_match_original") is True
                                             and dec.get("content_crc_ok") is True)
        elif wanted == "provenance-reject":
            # The rebuild tool itself only decodes; the provenance decision is
            # asserted by the acceptance engine/tests. Here we record that the
            # target is the re-sealed alternative stream which still decodes
            # to identical pixels (the collision property).
            checks["black_pixels_still_decode"] = dec.get("outcome") == "decoded"
        elif wanted == "grid-diverge-then-content-crc":
            checks["content_crc_rejected_or_mismatch"] = (
                dec.get("outcome") == "rejected"
                and dec.get("location", {}).get("stage") == "content-crc"
            ) or dec.get("content_crc_ok") is False
    return checks


def write_bundle(bundle_dir: str | Path, seed: dict[str, Any],
                 files: dict[str, bytes], analysis: dict[str, Any] | None = None) -> Path:
    out = Path(bundle_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "seed.json").write_text(json.dumps(seed, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, blob in files.items():
        if "/" in name or name.startswith(".."):
            raise ValueError(f"unsafe bundle file name {name!r}")
        (out / name).write_bytes(blob)
    if analysis is not None:
        (out / "result.json").write_text(
            json.dumps(analysis, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rebuild an acceptance seed into image + streams.")
    ap.add_argument("seed", help="seed.json path or bundle directory")
    ap.add_argument("--out", help="output directory (default: ./acceptance-rebuild-<seed_id>)")
    args = ap.parse_args(argv)

    seed = load_seed(args.seed)
    out = Path(args.out) if args.out else Path(f"acceptance-rebuild-{seed.get('seed_id', 'seed')}")
    files = rebuild_seed(seed)
    analysis = analyze_seed(seed, files)
    write_bundle(out, seed, files, analysis)
    print(f"seed {seed.get('seed_id')!r} rebuilt into {out}")
    for name, blob in files.items():
        print(f"  {name:24s} {len(blob):8d} bytes")
    print("analysis:", json.dumps(analysis.get("decode"), ensure_ascii=False))
    if analysis.get("recovery"):
        print("recovery:", json.dumps({k: v for k, v in analysis["recovery"].items()
                                       if k != "block_row_hex"}, ensure_ascii=False)[:800])
    matches = analysis.get("expect_matches", {})
    if matches:
        print("expect checks:", json.dumps(matches, ensure_ascii=False))
        if not all(matches.values()):
            print("WARNING: some seed expectations did not reproduce")
            return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
