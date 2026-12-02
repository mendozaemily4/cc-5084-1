"""Independent acceptance layer tests.

These tests exercise the verification architecture itself:

* hand-derived golden stage literals vs the structurally independent
  reference decoder and the production decoder on forged streams;
* every catalog case (including B64) cross-decoded by both paths;
* the wraparound legal/missing-restart artifacts, block-index recovery,
  forward/reverse bit-equality and the bad-seed propagation boundary;
* the all-black hash-collision provenance decision;
* every-prefix and random-cut truncation cleanliness;
* the broad bit-width/channel/layout/predictor matrix;
* controlled mutations with offset correspondence;
* CPU/memory bounded subprocess probes;
* single-seed rebuild byte-reproduction and the runner artifacts;
* the new GUI HTTP endpoints (regression window integration).

Run::

    python -m unittest tests.test_acceptance -v
    python -m unittest discover -s tests
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from acceptance import engine  # noqa: E402
from acceptance.catalog import (  # noqa: E402
    CASES_BY_ID,
    CASE_BLACK_COLLISION,
    CASE_INTERLEAVED16,
    CASE_WRAP_RESTART,
    golden_blocks_to_forge,
    SU,
)
from acceptance.fixtures import canonical_raw_bytes  # noqa: E402
from acceptance.forge import crc32_ieee, forge_iic  # noqa: E402
from acceptance.mutate import (  # noqa: E402
    apply_mutation,
    resolve_standard_mutations,
    resealed_seed_mutation,
    semantic_mode_mutation,
    semantic_entropy_switch,
)
from acceptance.rebuild import analyze_seed, rebuild_seed, write_bundle  # noqa: E402
from acceptance.reference import (  # noqa: E402
    IndependentDecoder,
    RefBlockRejected,
    RefCrc,
    strip_ranges,
)


def _forge_case_stream(case) -> bytes:
    img = case.image
    return forge_iic(
        width=img["width"], height=img["height"], channels=img["channels"],
        bits=img["bits"], layout=img["layout"], predictor=case.predictor,
        entropy=case.entropy, block_rows=case.block_rows,
        blocks=golden_blocks_to_forge(case),
        content_crc=crc32_ieee(canonical_raw_bytes(img)),
    )


class TestGoldenStages(unittest.TestCase):
    """The three hand-derived oracle tables must match stage-for-stage."""

    def test_wrap_restart_stages_and_both_decoders(self):
        case = CASE_WRAP_RESTART
        stream = _forge_case_stream(case)
        res = IndependentDecoder(stream).decode_all(verify_content_crc=True)
        golden = [st for gb in case.golden for st in gb.stages]
        observed = [(s.x, s.y, s.c, s.left, s.top, s.tl, s.pred, s.rule,
                     s.residual, s.mapped, s.value)
                    for tr in res.traces for s in tr.stages]
        self.assertEqual(len(observed), len(golden))
        for i, (g, o) in enumerate(zip(golden, observed)):
            self.assertEqual(o, g, f"stage {i} mismatch:\n golden={g}\n got={o}")
        self.assertEqual(engine.flat_from_grid(res.grid, case.spec()),
                         case.image["samples"])
        from intimg.codec import decode_bytes

        main = decode_bytes(stream)
        self.assertEqual(list(main.image.samples), case.image["samples"])
        self.assertTrue(main.crc_verified)

    def test_black_collision_stage_rules(self):
        case = CASE_BLACK_COLLISION
        stream = _forge_case_stream(case)
        res = IndependentDecoder(stream).decode_all(verify_content_crc=True)
        rules = [s.rule for tr in res.traces for s in tr.stages]
        self.assertEqual(rules, ["anchor-seed", "paeth-fallback-left",
                                 "paeth-fallback-top", "paeth"])
        self.assertEqual(res.canonical_raw, canonical_raw_bytes(case.image))

    def test_interleaved16_stage_table(self):
        case = CASE_INTERLEAVED16
        stream = _forge_case_stream(case)
        res = IndependentDecoder(stream).decode_all(verify_content_crc=True)
        golden_us = [st[SU] for gb in case.golden for st in gb.stages]
        observed_us = [s.mapped for tr in res.traces for s in tr.stages]
        self.assertEqual(observed_us, golden_us)
        self.assertEqual(engine.flat_from_grid(res.grid, case.spec()),
                         case.image["samples"])
        from intimg.codec import decode_bytes

        self.assertEqual(list(decode_bytes(stream).image.samples),
                         case.image["samples"])


class TestCatalogCrossDecode(unittest.TestCase):
    def test_every_catalog_case_three_way(self):
        report, ctx = engine.run_suite(quick=True)
        catalog_checks = [c for c in report["checks"]
                          if c["check_id"].startswith("catalog/")]
        self.assertEqual(len(catalog_checks), 4)  # golden three are separate
        for c in catalog_checks:
            self.assertTrue(c["passed"], f"{c['check_id']} failed: {c['evidence']}")
        golden_checks = [c for c in report["checks"] if c["check_id"].startswith("golden/")]
        self.assertEqual(len(golden_checks), 3)
        for c in golden_checks:
            self.assertTrue(c["passed"], f"{c['check_id']} failed: {c['evidence']}")
        self.assertTrue(report["summary"]["ok"])

    def test_b64_and_large_landmarks(self):
        for cid in ("big_boundary_b64", "big_boundary_b16", "interleave_chan4_b12",
                    "extreme_pairs_b8"):
            case = CASES_BY_ID[cid]
            stream, _info = engine.build_case_stream(case)
            res = IndependentDecoder(stream).decode_all(verify_content_crc=True)
            self.assertEqual(engine.flat_from_grid(res.grid, case.spec()),
                             case.image["samples"], cid)
            if case.landmarks:
                for x, y, ch, want in case.landmarks:
                    self.assertEqual(res.grid[(x, y, ch)], want,
                                     f"{cid} landmark ({x},{y},{ch})")


class TestSpecialArtifacts(unittest.TestCase):
    def setUp(self):
        self.report, self.ctx = engine.run_suite(quick=True)
        self.art = self.ctx["artifacts"]

    def test_missing_restart_isolation_and_reverse_equality(self):
        missing = self.art["A_missing_restart"]
        dec = IndependentDecoder(missing)
        forward, rejected_f = dec.recover(order="forward")
        reverse, _ = dec.recover(order="reverse")
        self.assertEqual(sorted(forward), [0, 2])
        self.assertEqual(sorted(reverse), [0, 2])
        self.assertIn(1, rejected_f)
        self.assertIsInstance(rejected_f[1], RefBlockRejected)
        loc = rejected_f[1].location()
        self.assertEqual(loc["stage"], "seed")
        # block 1 payload is exactly 11 meta bytes; seed starts at payload+11
        strip1 = [s for s in strip_ranges(missing) if s["index"] == 1][0]
        self.assertEqual(loc["byte_offset"], strip1["payload_offset"] + 11)
        self.assertEqual(loc["bit_offset"], loc["byte_offset"] * 8)
        for idx in (0, 2):
            self.assertEqual(forward[idx].canonical_block_bytes,
                             reverse[idx].canonical_block_bytes)
            row = CASE_WRAP_RESTART.image["samples"][idx * 4:(idx + 1) * 4]
            self.assertEqual(forward[idx].canonical_block_bytes, bytes(row))
        # Next strip first column / full row intact.
        b2 = dec.decode_block(2)
        self.assertEqual(b2.grid[(0, 2, 0)], 255)
        self.assertEqual([b2.grid[(x, 2, 0)] for x in range(4)],
                         [255, 0, 64, 64])
        # Production decoder rejects the missing seed too.
        from intimg.codec import decode_bytes
        from intimg.errors import IntImgError

        with self.assertRaises(IntImgError):
            decode_bytes(missing)

    def test_bad_seed_propagation_boundary(self):
        bad = self.art["A_bad_seed"]
        res = IndependentDecoder(bad).decode_all(verify_content_crc=False)
        self.assertEqual([res.grid[(x, 0, 0)] for x in range(4)],
                         [0, 10, 128, 255])
        self.assertEqual([res.grid[(x, 1, 0)] for x in range(4)],
                         [1, 201, 2, 1])
        self.assertEqual([res.grid[(x, 2, 0)] for x in range(4)],
                         [255, 0, 64, 64])
        with self.assertRaises(RefCrc):
            IndependentDecoder(bad).decode_all(verify_content_crc=True)
        from intimg.codec import decode_bytes

        with self.assertRaises(Exception):
            decode_bytes(bad)  # production content CRC check

    def test_black_collision_provenance_decision(self):
        legal = self.art["B_black_legal"]
        mutated = self.art["B_black_mode_mut"]
        rb = IndependentDecoder(legal).decode_all()
        rm = IndependentDecoder(mutated).decode_all()
        self.assertEqual(rb.canonical_raw, rm.canonical_raw)
        self.assertEqual(rb.canonical_raw, canonical_raw_bytes(CASE_BLACK_COLLISION.image))
        self.assertEqual(legal[25], 3)
        self.assertEqual(mutated[25], 1)
        # Engine special check encodes the decision rule and must pass.
        special = [c for c in self.report["checks"]
                   if c["check_id"] == "special/B-black-collision-decision"]
        self.assertTrue(special and special[0]["passed"])

    def test_special_checks_all_pass(self):
        for cid in ("special/A-legal-restart",
                    "special/A-missing-restart-isolation",
                    "special/A-bad-seed-propagation-boundary",
                    "special/B-black-collision-decision",
                    "special/C-entropy-rule-switch"):
            c = [c for c in self.report["checks"] if c["check_id"] == cid]
            self.assertTrue(c and c[0]["passed"],
                            f"{cid}: {c[0]['evidence'] if c else 'missing'}")


class TestCutsAndMatrix(unittest.TestCase):
    def test_every_prefix_clean(self):
        report, _ctx = engine.run_suite(quick=True)
        for cid in ("cuts/every-prefix/hand_wrap_restart",
                    "cuts/every-prefix/hand_black_collision",
                    "cuts/every-prefix/hand_interleave_b16"):
            c = [c for c in report["checks"] if c["check_id"] == cid]
            self.assertTrue(c and c[0]["passed"], f"{cid}: {c[0]['evidence'] if c else 'missing'}")

    def test_quick_matrix_green(self):
        mx = engine.run_matrix(quick=True)
        self.assertEqual(mx["failed"], 0, json.dumps(mx["failures"], ensure_ascii=False))
        self.assertGreaterEqual(mx["total"], 20)


class TestMutations(unittest.TestCase):
    def test_standard_catalog_all_detected_with_offsets(self):
        case = CASE_WRAP_RESTART
        stream, _ = engine.build_case_stream(case)
        mutations = resolve_standard_mutations(stream)
        self.assertEqual(len(mutations), 6)
        for m in mutations:
            rec, _mutated = engine.evaluate_mutation(case, stream, m)
            self.assertTrue(rec["detected"],
                            f"{m.mid} undetected: ref={rec.get('ref')} main={rec.get('main')}")
            info = rec["injection"]
            self.assertIsNotNone(info.get("byte_offset"))
            self.assertEqual(info["bit_offset"], info["byte_offset"] * 8)

    def test_semantic_mode_and_entropy_mutations(self):
        case = CASE_BLACK_COLLISION
        stream, _ = engine.build_case_stream(case)
        rec_mode, _ = engine.evaluate_mutation(
            case, stream, semantic_mode_mutation(field="predictor", value=1))
        # Pixel-identical collision stream: detection is the provenance rule
        # exercised by the engine special check, not a decode failure.
        self.assertIn(rec_mode["ref"]["outcome"], ("decoded", "rejected"))

        wrap = CASE_WRAP_RESTART
        wstream, _ = engine.build_case_stream(wrap)
        rec_ent, _ = engine.evaluate_mutation(wrap, wstream, semantic_entropy_switch())
        self.assertTrue(rec_ent["detected"], rec_ent)

    def test_mutation_apply_preserves_length_for_single_byte(self):
        stream = _forge_case_stream(CASE_WRAP_RESTART)
        m = resealed_seed_mutation(1, 7)
        mutated, info = apply_mutation(stream, m)
        self.assertEqual(len(mutated), len(stream))
        self.assertTrue(info["crc_resealed"])
        # Resealed block still parses at container level.
        IndependentDecoder(mutated)


class TestBoundedProbes(unittest.TestCase):
    def test_limit_selftest_enforces_cpu_and_memory(self):
        from acceptance.bounded import limit_selftest

        st = limit_selftest()
        self.assertTrue(st["cpu_limit_enforced"], st["spin_probe"])
        self.assertTrue(st["memory_limit_enforced"], st["alloc_probe"])

    def test_corrupted_probe_reports_location_under_limits(self):
        report, ctx = engine.run_suite(quick=True)
        bounded = report["bounded"]
        self.assertTrue(bounded["passed"])
        names = {p["probe_name"]: p for p in bounded["probes"]}
        miss = names["missing-restart/ref"]
        self.assertEqual(miss["outcome"], "rejected")
        self.assertEqual(miss["error"]["stage"], "seed")
        self.assertIsNotNone(miss["error"]["byte_offset"])
        for p in bounded["probes"]:
            self.assertLessEqual(p.get("wall_s", 0) + 0.01,
                                 p["limits"]["wall_seconds"] + 5)


class TestSeedRebuild(unittest.TestCase):
    def test_seeds_rebuild_and_reproduce_bytes(self):
        report, ctx = engine.run_suite(quick=True)
        self.assertGreaterEqual(len(ctx["seeds"]), 6)
        for seed in ctx["seeds"]:
            files = rebuild_seed(seed)
            analysis = analyze_seed(seed, files)
            self.assertTrue(all(analysis.get("expect_matches", {}).values()),
                            f"seed {seed['seed_id']} expectations failed: "
                            f"{analysis.get('expect_matches')}")
            tmp = Path(tempfile.mkdtemp(prefix="acc-seed-"))
            try:
                out = write_bundle(tmp / seed["seed_id"], seed, files, analysis)
                self.assertTrue((out / "seed.json").exists())
                self.assertTrue((out / "result.json").exists())
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

        by_id = {s["seed_id"]: s for s in ctx["seeds"]}
        # Byte-identical reproduction of the exact streams the suite checked.
        missing_seed = by_id["wrap-missing-restart"]
        files = rebuild_seed(missing_seed)
        self.assertEqual(files["legal.iic"], ctx["artifacts"]["A_legal"])
        self.assertEqual(files["target.iic"], ctx["artifacts"]["A_missing_restart"])
        bad_seed = by_id["wrap-bad-seed-propagation"]
        self.assertEqual(rebuild_seed(bad_seed)["target.iic"],
                         ctx["artifacts"]["A_bad_seed"])
        black_seed = by_id["black-mode-collision"]
        self.assertEqual(rebuild_seed(black_seed)["target.iic"],
                         ctx["artifacts"]["B_black_mode_mut"])
        gold = by_id["golden-hand_wrap_restart"]
        self.assertEqual(rebuild_seed(gold)["legal.iic"],
                         ctx["streams"]["hand_wrap_restart"])

    def test_rebuild_cli_main(self):
        from acceptance.rebuild import main as rebuild_main

        report, ctx = engine.run_suite(quick=True)
        seed = [s for s in ctx["seeds"] if s["seed_id"] == "wrap-missing-restart"][0]
        tmp = Path(tempfile.mkdtemp(prefix="acc-cli-"))
        bundle = tmp / "bundle"
        files = rebuild_seed(seed)
        write_bundle(bundle, seed, files, analyze_seed(seed, files))
        out = tmp / "rebuilt"
        rc = rebuild_main([str(bundle), "--out", str(out)])
        self.assertEqual(rc, 0)
        self.assertTrue((out / "target.iic").exists())
        self.assertTrue((out / "original.raw").exists())
        shutil.rmtree(tmp, ignore_errors=True)


class TestRunnerArtifacts(unittest.TestCase):
    def test_runner_writes_report_and_bundles(self):
        from acceptance.runner import main as runner_main

        tmp = Path(tempfile.mkdtemp(prefix="acc-report-"))
        try:
            rc = runner_main(["--out", str(tmp), "--quick"])
            self.assertEqual(rc, 0)
            self.assertTrue((tmp / "acceptance-report.json").exists())
            self.assertTrue((tmp / "acceptance-report.md").exists())
            idx = json.loads((tmp / "bundles" / "bundle-index.json").read_text())
            self.assertGreaterEqual(len(idx["bundles"]), 6)
            for b in idx["bundles"]:
                self.assertTrue(all(b["expect_matches"].values()), b)
            report = json.loads((tmp / "acceptance-report.json").read_text())
            self.assertTrue(report["summary"]["ok"])
            self.assertGreaterEqual(len(report["metrics"]), 6)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestAcceptanceHTTPAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from intimg.webapp import _Handler

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def _get(self, route):
        with urllib.request.urlopen(self.base + route, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode())

    def _post_json(self, route, obj):
        req = urllib.request.Request(
            self.base + route, data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_regression_cases_listed(self):
        status, data = self._get("/api/regression-cases")
        self.assertEqual(status, 200)
        ids = [c["id"] for c in data["cases"]]
        self.assertIn("hand_wrap_restart", ids)
        self.assertIn("hand_interleave_b16", ids)
        self.assertNotIn("big_boundary_b64", ids)  # GUI is 32-bit-canvas bounded

    def test_regression_load_encode_acceptance_verify(self):
        status, loaded = self._post_json("/api/regression-load",
                                         {"case_id": "hand_wrap_restart"})
        self.assertEqual(status, 200, loaded)
        src = loaded["source"]
        self.assertEqual(len(src["samples"]), 12)
        self.assertEqual(loaded["options"]["predictor"], "1")
        self.assertEqual(loaded["options"]["entropy"], "gr")
        self.assertEqual(loaded["options"]["block_rows"], "1")

        status, enc = self._post_json("/api/encode", {
            "width": src["width"], "height": src["height"], "channels": src["channels"],
            "bits": src["bits"], "layout": src["layout"], "samples": src["samples"],
            "predictor": 1, "entropy": "gr", "block_rows": 1,
        })
        self.assertEqual(status, 200, enc)
        self.assertEqual(enc["stats"]["mismatches"], 0)

        status, acc = self._post_json("/api/acceptance-verify", {
            "case_id": "hand_wrap_restart", "iic_b64": enc["iic_b64"]})
        self.assertEqual(status, 200, acc)
        self.assertTrue(acc["ok"], acc)
        self.assertTrue(acc["samples_match"])
        self.assertEqual(acc["anomaly_total"], 0)
        self.assertEqual(acc["stage_count"], 12)
        self.assertEqual(acc["outcome"], "decoded")
        self.assertIn("anchor-seed", acc["rule_counts"])

    def test_acceptance_suite_endpoint(self):
        status, data = self._post_json("/api/acceptance-suite", {"quick": True})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"], [f for f in data["failures"]])
        self.assertGreaterEqual(data["checks_passed"], 21)
        self.assertTrue(data["bounded_passed"])

    def test_unknown_case_is_400(self):
        status, data = self._post_json("/api/regression-load", {"case_id": "nope"})
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
