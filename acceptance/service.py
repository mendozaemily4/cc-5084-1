"""GUI-facing facade for the independent acceptance layer.

The compression comparison window uses these functions to:

* list the deterministic regression cases that can be opened from the GUI;
* load one case's original integer image + recommended options into the same
  source pipeline used by manual file/pattern loading;
* independently verify a stream produced by the GUI encode button with the
  structure-different reference decoder (stage traces, pointwise diff,
  anomaly coordinates, metrics);
* run the in-process acceptance suite for the "run acceptance" button.

This module is deliberately read-only with respect to ``intimg`` encoding:
the GUI encode still goes through the production ``/api/encode`` path; the
acceptance service only *re-decodes* the resulting bytes independently.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

from .catalog import CASES_BY_ID, GUI_CASES
from .engine import (
    compute_metrics,
    flat_from_grid,
    run_suite,
    stage_to_dict,
)
from .fixtures import pixel_fingerprint
from .reference import IndependentDecoder, RefError

ENTROPY_TO_JS = {0: "gr", 1: "raw"}
ENTROPY_FROM_JS = {"gr": 0, "raw": 1}

MAX_ANOMALIES_RETURNED = 200
STAGE_PREVIEW = 24


def list_gui_cases() -> dict[str, Any]:
    return {
        "ok": True,
        "cases": [
            {
                "id": c.id,
                "title": c.title,
                "description": c.description,
                "tags": list(c.tags),
                "spec": c.spec(),
                "options": {
                    "predictor": c.predictor,
                    "entropy": ENTROPY_TO_JS[c.entropy],
                    "block_rows": c.block_rows,
                },
                "landmark_count": len(c.landmarks or []),
            }
            for c in GUI_CASES
        ],
    }


def load_gui_case(case_id: str) -> dict[str, Any]:
    case = CASES_BY_ID.get(case_id)
    if case is None or not case.gui:
        raise KeyError(f"unknown or GUI-disabled regression case: {case_id!r}")
    img = case.image
    return {
        "ok": True,
        "case": {
            "id": case.id,
            "title": case.title,
            "description": case.description,
            "tags": list(case.tags),
            "origin": case.origin,
            "landmarks": case.landmarks or [],
        },
        "source": {
            "width": img["width"], "height": img["height"],
            "channels": img["channels"], "bits": img["bits"],
            "layout": img.get("layout", 0), "samples": list(img["samples"]),
        },
        "options": {
            "predictor": str(case.predictor),
            "entropy": ENTROPY_TO_JS[case.entropy],
            "block_rows": str(case.block_rows),
        },
        "fingerprint": pixel_fingerprint(img),
    }


def _decode_b64(iic_b64: str) -> bytes:
    if not isinstance(iic_b64, str) or not iic_b64:
        raise ValueError("iic_b64 is required")
    try:
        return base64.b64decode(iic_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"invalid base64 IIC payload: {exc}") from exc


def verify_interactive(case_id: str | None, iic_b64: str) -> dict[str, Any]:
    """Independently verify a GUI-produced stream against its regression case."""
    data = _decode_b64(iic_b64)
    case = CASES_BY_ID[case_id] if case_id else None
    img = case.image if case is not None else None

    result: dict[str, Any] = {
        "ok": False,
        "case_id": case_id,
        "stream_bytes": len(data),
        "anomalies": [],
        "anomaly_total": 0,
        "stage_preview": [],
        "rule_counts": {},
    }

    try:
        dec = IndependentDecoder(data)
        res = dec.decode_all(verify_content_crc=False)
    except RefError as exc:
        result["outcome"] = "rejected"
        result["location"] = exc.location()
        result["error_type"] = type(exc).__name__
        return result

    result["outcome"] = "decoded"
    result["content_crc_ok"] = res.content_crc_ok
    result["trl_content_crc_stored"] = res.trl_crc_stored
    result["block_count"] = len(res.traces)
    stages = [st for tr in res.traces for st in tr.stages]
    result["stage_count"] = len(stages)
    result["header"] = {
        "width": res.header.width, "height": res.header.height,
        "channels": res.header.channels, "bits": res.header.bits,
        "layout": res.header.layout, "predictor": res.header.predictor,
        "entropy": res.header.entropy, "block_rows": res.header.block_rows,
    }
    rule_counts: dict[str, int] = {}
    for st in stages:
        rule_counts[st.rule] = rule_counts.get(st.rule, 0) + 1
    result["rule_counts"] = rule_counts
    result["stage_preview"] = [stage_to_dict(s) for s in stages[:STAGE_PREVIEW]]

    if img is not None:
        got = flat_from_grid(res.grid, case.spec())
        expected = img["samples"]
        anomalies = []
        for i, (want, obs) in enumerate(zip(expected, got)):
            if want != obs:
                # Recover coordinate for reporting.
                w, h, c, layout = img["width"], img["height"], img["channels"], img.get("layout", 0)
                if layout == 0:
                    y, rem = divmod(i, w)
                    x, ch = divmod(rem, c)
                else:
                    ch, rem = divmod(i, w * h)
                    y, x = divmod(rem, w)
                anomalies.append({"flat_index": i, "coord": [x, y, ch],
                                  "expected": want, "actual": obs,
                                  "kind": "reconstruction-mismatch"})
        result["anomaly_total"] = len(anomalies)
        result["anomalies"] = anomalies[:MAX_ANOMALIES_RETURNED]
        result["samples_match"] = not anomalies and len(got) == len(expected)
        result["fingerprint_match"] = (
            pixel_fingerprint({"width": img["width"], "height": img["height"],
                               "channels": img["channels"], "bits": img["bits"],
                               "layout": img.get("layout", 0), "samples": got})
            == pixel_fingerprint(img)
        )
        result["metrics"] = compute_metrics(case, data, {"origin": "gui-interactive"})
        result["ok"] = bool(result["samples_match"] and res.content_crc_ok
                            and len(stages) == len(expected))
    else:
        result["samples_match"] = None
        result["ok"] = True
    return result


def run_suite_summary(*, quick: bool = True) -> dict[str, Any]:
    report, _ctx = run_suite(quick=quick)
    s = report["summary"]
    return {
        "ok": s["ok"],
        "mode": report["mode"],
        "elapsed_s": s["elapsed_s"],
        "checks_total": s["checks_total"],
        "checks_passed": s["checks_passed"],
        "checks_failed": s["checks_failed"],
        "matrix": s["matrix"],
        "bounded_passed": s["bounded_passed"],
        "verified_sample_ids": s["verified_sample_ids"],
        "checks": [{"check_id": c["check_id"], "title": c["title"], "passed": c["passed"]}
                   for c in report["checks"]],
        "failures": report["failures"],
        "bounded": {
            "passed": report["bounded"]["passed"],
            "limit_selftest": {
                "cpu_limit_enforced": report["bounded"]["limit_selftest"]["cpu_limit_enforced"],
                "memory_limit_enforced": report["bounded"]["limit_selftest"]["memory_limit_enforced"],
            },
            "probes": [{"name": p.get("probe_name"), "outcome": p.get("outcome"),
                        "stage": (p.get("error") or {}).get("stage") if isinstance(p.get("error"), dict) else None,
                        "byte_offset": (p.get("error") or {}).get("byte_offset") if isinstance(p.get("error"), dict) else None}
                       for p in report["bounded"]["probes"]],
        },
        "metrics": report["metrics"],
        "report_hint": "Full JSON/Markdown report is generated by `python3 -m acceptance.run`.",
    }
