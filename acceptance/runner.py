"""Acceptance suite entry point.

    python3 -m acceptance.run [--out reports/acceptance] [--quick]

Runs :func:`acceptance.engine.run_suite`, writes ``acceptance-report.json``
and ``acceptance-report.md``, and materializes one rebuildable bundle per
deterministic seed under ``<out>/bundles/<seed_id>/`` (seed.json + rebuilt
original image + legal/target streams + result.json).

Exit code is 0 only when every acceptance check, the matrix and the resource
limit self-tests pass.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import run_suite
from .rebuild import analyze_seed, rebuild_seed, write_bundle
from .report import render_markdown

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "reports" / "acceptance"


def materialize_bundles(out_dir: Path, seeds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    index: list[dict[str, Any]] = []
    bundles_root = out_dir / "bundles"
    for seed in seeds:
        sid = seed["seed_id"]
        bdir = bundles_root / sid
        files = rebuild_seed(seed)
        analysis = analyze_seed(seed, files)
        write_bundle(bdir, seed, files, analysis)
        expect = seed.get("expect", {})
        summary = {k: expect[k] for k in ("outcome", "rejected_block", "stage",
                                          "byte_offset", "bit_offset") if k in expect}
        index.append({
            "seed_id": sid,
            "title": seed.get("title", ""),
            "path": str(bdir.relative_to(ROOT)) if bdir.is_relative_to(ROOT) else str(bdir),
            "expect_summary": summary,
            "expect_matches": analysis.get("expect_matches", {}),
            "target_outcome": (analysis.get("decode") or {}).get("outcome"),
        })
    (bundles_root / "bundle-index.json").write_text(
        json.dumps({"schema": "iic-acceptance-bundle-index/1", "bundles": index},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return index


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the independent IIC1 acceptance suite.")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="report output directory")
    ap.add_argument("--quick", action="store_true", help="reduced matrix/mutation/cut coverage")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    report, ctx = run_suite(quick=args.quick)
    bundle_index = materialize_bundles(out_dir, ctx["seeds"])

    (out_dir / "acceptance-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md = render_markdown(report, bundle_index=bundle_index)
    (out_dir / "acceptance-report.md").write_text(md, encoding="utf-8")

    s = report["summary"]
    print("=" * 72)
    print(f"IIC1 acceptance suite ({report['mode']}) -> {out_dir}")
    print(f"checks {s['checks_passed']}/{s['checks_total']} passed; "
          f"matrix {s['matrix']['passed']}/{s['matrix']['total']}; "
          f"bounded={s['bounded_passed']}; ok={s['ok']}; elapsed={s['elapsed_s']}s")
    print(f"report: {out_dir / 'acceptance-report.md'}")
    print(f"bundles: {len(bundle_index)} seeds under {out_dir / 'bundles'}")
    for b in bundle_index:
        print(f"  - {b['seed_id']:28s} target={b['target_outcome']} "
              f"expect_matches={b['expect_matches']}")
    if report["failures"]:
        print("\nFAILURES:")
        for f in report["failures"]:
            print(f"  ✗ {f['check_id']}: {f['title']}")
    print("=" * 72)
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
