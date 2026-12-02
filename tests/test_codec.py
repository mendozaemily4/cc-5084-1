"""Pointwise correctness, format robustness, chunked-read and HTTP API tests.

Run from the repository root::

    python -m unittest discover -s tests -v

or via the CLI::

    python -m intimg.cli selftest
"""

from __future__ import annotations

import json
import base64
import os
import random
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from intimg.bitio import ChunkFeed, split_chunks  # noqa: E402
from intimg.codec import (  # noqa: E402
    EncodeOptions,
    decode_bytes,
    decode_chunks,
    decode_reader,
    encode_image,
    images_equal,
)
from intimg.errors import IntImgError  # noqa: E402
from intimg.model import (  # noqa: E402
    ENT_GR,
    ENT_RAW,
    LAYOUT_PLANE,
    LAYOUT_PIXEL,
    PRED_AVG,
    PRED_LEFT,
    PRED_NONE,
    PRED_PAETH,
    PRED_TOP,
    Image,
)
from intimg.rawio import dump_raw_bytes, load_raw_bytes, make_pattern  # noqa: E402

PREDICTORS = [PRED_NONE, PRED_LEFT, PRED_TOP, PRED_PAETH, PRED_AVG]
BIT_WIDTHS = [1, 2, 8, 10, 12, 16, 32, 64]


def assert_roundtrip(testcase: unittest.TestCase, image: Image, **options) -> bytes:
    opts = EncodeOptions(**options)
    data, report = encode_image(image, opts)
    result = decode_bytes(data)
    testcase.assertTrue(images_equal(result.image, image),
                        f"roundtrip mismatch for {image.width}x{image.height} "
                        f"C={image.channels} B={image.bits} opts={options}")
    # Segment accounting must exactly cover the file.
    testcase.assertEqual(sum(s.bytes for s in report.segments), report.total_bytes)
    testcase.assertTrue(result.crc_verified)
    return data


class TestPatternPointwise(unittest.TestCase):
    def test_all_named_patterns_all_modes(self):
        for name in ("ramp", "extrema", "adjacent", "interleaved", "random"):
            for bits in (8, 12, 16):
                for channels in (1, 3, 4):
                    img = make_pattern(name, 24, 16, channels, bits, seed=2024)
                    for pred in PREDICTORS:
                        for entropy in (ENT_GR, ENT_RAW):
                            for block_rows in (1, 5, 16, 32):
                                with self.subTest(
                                    name=name, bits=bits, channels=channels,
                                    pred=pred, entropy=entropy, block_rows=block_rows,
                                ):
                                    assert_roundtrip(
                                        self, img, predictor=pred, entropy=entropy,
                                        block_rows=block_rows,
                                    )

    def test_high_bit_depths_and_wide_arithmetic(self):
        for bits in BIT_WIDTHS:
            m = (1 << bits) - 1
            # Explicit min/max adjacency in both axes and both directions.
            samples = [
                0, m, m, 0,
                m, 0, 0, m,
                0, 0, m, m,
                m, m, 0, 0,
            ]
            img = Image(4, 4, 1, bits, LAYOUT_PIXEL, samples)
            for pred in PREDICTORS:
                assert_roundtrip(self, img, predictor=pred, block_rows=1)
                assert_roundtrip(self, img, predictor=pred, block_rows=4)
                assert_roundtrip(self, img, predictor=pred, entropy=ENT_RAW)

    def test_interleaved_channels_are_not_swapped(self):
        # C=4 with four channel-specific ramps; a channel mix-up must fail.
        img = make_pattern("interleaved", 32, 16, 4, 16, seed=99)
        data = assert_roundtrip(self, img, predictor=PRED_PAETH, block_rows=4)
        dec = decode_bytes(data).image
        for y in range(img.height):
            for x in range(img.width):
                for c in range(4):
                    self.assertEqual(dec.get(x, y, c), img.get(x, y, c),
                                     f"channel swap at ({x},{y},c={c})")

    def test_random_samples_large(self):
        img = make_pattern("random", 128, 96, 3, 16, seed=424242)
        data = assert_roundtrip(self, img, predictor=PRED_PAETH, block_rows=8)
        # Also verify via an independent raw serialization round trip.
        raw = dump_raw_bytes(img, "le")
        reloaded = load_raw_bytes(raw, 128, 96, 3, 16, LAYOUT_PIXEL, "le")
        self.assertEqual(reloaded.samples, img.samples)
        dec = decode_bytes(data).image
        self.assertEqual(dump_raw_bytes(dec, "le"), raw)


class TestExhaustiveTiny(unittest.TestCase):
    def test_every_2bit_2x2_image(self):
        # 4^4 = 256 images; every predictor must reconstruct exactly.
        for combo in range(1 << 8):  # 4 samples × 2 bits
            samples = [(combo >> (2 * i)) & 0b11 for i in range(4)]
            img = Image(2, 2, 1, 2, LAYOUT_PIXEL, samples)
            for pred in PREDICTORS:
                data, _ = encode_image(img, EncodeOptions(predictor=pred, block_rows=1))
                dec = decode_bytes(data)
                self.assertEqual(dec.image.samples, samples,
                                 f"combo={combo:08b} pred={pred}")

    def test_exhaustive_3bit_pair_extremes(self):
        # Every ordered pair (a,b) of 3-bit values adjacent in a 2x1 image.
        for a in range(8):
            for b in range(8):
                img = Image(2, 1, 1, 3, LAYOUT_PIXEL, [a, b])
                for pred in PREDICTORS:
                    data = assert_roundtrip(self, img, predictor=pred, block_rows=1)
                    self.assertEqual(decode_bytes(data).image.samples, [a, b])


class TestLayouts(unittest.TestCase):
    def _to_plane(self, img: Image) -> Image:
        px = img.samples[:]
        w, h, c = img.width, img.height, img.channels
        plane = [0] * len(px)
        for y in range(h):
            for x in range(w):
                for ch in range(c):
                    plane[ch * w * h + y * w + x] = px[(y * w + x) * c + ch]
        return Image(w, h, c, img.bits, LAYOUT_PLANE, plane)

    def test_planar_roundtrip_all_predictors(self):
        for name in ("ramp", "extrema", "interleaved", "random", "adjacent"):
            px = make_pattern(name, 33, 19, 3, 11, seed=5)
            plane = self._to_plane(px)
            for pred in PREDICTORS:
                data = assert_roundtrip(self, plane, predictor=pred, block_rows=3)
                dec = decode_bytes(data)
                self.assertEqual(dec.image.layout, LAYOUT_PLANE)
                # Coordinate-wise equality against the pixel pattern too.
                for y in range(px.height):
                    for x in range(px.width):
                        for c in range(px.channels):
                            self.assertEqual(dec.image.get(x, y, c), px.get(x, y, c))

    def test_packed_bit_raw_io(self):
        img = make_pattern("ramp", 17, 11, 2, 10, seed=3)
        packed = dump_raw_bytes(img, "bits")
        self.assertEqual(len(packed), (img.width * img.height * 2 * 10 + 7) // 8)
        loaded = load_raw_bytes(packed, 17, 11, 2, 10, LAYOUT_PIXEL, "bits")
        self.assertEqual(loaded.samples, img.samples)


class TestEmptyAndBoundaries(unittest.TestCase):
    def test_empty_image_stream(self):
        img = Image(0, 0, 3, 8, LAYOUT_PIXEL, [])
        data, report = encode_image(img)
        self.assertEqual(report.block_count, 0)
        dec = decode_bytes(data)
        self.assertEqual(dec.image.width, 0)
        self.assertEqual(dec.image.samples, [])
        self.assertTrue(dec.crc_verified)
        # Empty raw file loads with the empty spec.
        loaded = load_raw_bytes(b"", 0, 0, 3, 8)
        self.assertEqual(loaded.samples, [])
        # Non-empty bytes under an empty spec are a length error.
        with self.assertRaises(IntImgError):
            load_raw_bytes(b"\x00", 0, 0, 3, 8)

    def test_tail_block_short(self):
        # 10 rows with block_rows=3 -> bands 3,3,3,1 (tail insufficient block).
        img = make_pattern("random", 12, 10, 2, 8, seed=7)
        data, report = encode_image(img, EncodeOptions(block_rows=3))
        self.assertEqual([b.row_count for b in report.blocks], [3, 3, 3, 1])
        self.assertEqual([b.y0 for b in report.blocks], [0, 3, 6, 9])
        self.assertEqual(decode_bytes(data).image.samples, img.samples)

    def test_block_rows_larger_than_height(self):
        img = make_pattern("ramp", 8, 3, 1, 8)
        data, report = encode_image(img, EncodeOptions(block_rows=64))
        self.assertEqual(len(report.blocks), 1)
        self.assertEqual(report.blocks[0].row_count, 3)
        assert_roundtrip(self, img, block_rows=64)

    def test_invalid_specs_rejected(self):
        with self.assertRaises(IntImgError):
            Image(10, 10, 0, 8, samples=[])
        with self.assertRaises(IntImgError):
            Image(10, 0, 3, 8, samples=[])
        with self.assertRaises(IntImgError):
            Image(10, 10, 3, 0, samples=[0] * 300)
        with self.assertRaises(IntImgError):
            Image(10, 10, 3, 65, samples=[0] * 300)
        img = make_pattern("ramp", 4, 4, 1, 8)
        with self.assertRaises(IntImgError):
            encode_image(img, EncodeOptions(block_rows=0))
        with self.assertRaises(IntImgError):
            encode_image(img, EncodeOptions(predictor=99))


class TestChunkedReading(unittest.TestCase):
    def test_same_stream_many_fixed_chunk_sizes(self):
        img = make_pattern("random", 64, 40, 3, 16, seed=31337)
        data, _ = encode_image(img, EncodeOptions(predictor=PRED_PAETH, block_rows=6))
        baseline = decode_bytes(data).image
        for size in (1, 2, 3, 5, 7, 8, 13, 64, 256, 4096):
            with self.subTest(chunk_size=size):
                results = decode_chunks(data, [size])
                self.assertTrue(images_equal(results[size].image, baseline))
                # Direct feed through ChunkFeed as well.
                feed_result = decode_reader(ChunkFeed(split_chunks(data, size)))
                self.assertTrue(images_equal(feed_result.image, baseline))

    def test_irregular_random_chunk_boundaries(self):
        rng = random.Random(20261202)
        img = make_pattern("interleaved", 48, 32, 4, 12, seed=8)
        data, _ = encode_image(img, EncodeOptions(predictor=PRED_PAETH))
        baseline = decode_bytes(data).image
        for _ in range(20):
            cuts = sorted(rng.randrange(1, len(data)) for _ in range(rng.randint(1, 12)))
            chunks = []
            start = 0
            for cut in cuts + [len(data)]:
                chunks.append(data[start:cut])
                start = cut
            decoded = decode_reader(ChunkFeed(chunks))
            self.assertTrue(images_equal(decoded.image, baseline))

    def test_empty_stream_chunked(self):
        data, _ = encode_image(Image(0, 0, 2, 16, samples=[]))
        for size in (1, 3, 16):
            self.assertEqual(decode_chunks(data, [size])[size].image.samples, [])


class TestTruncationAndCorruption(unittest.TestCase):
    def setUp(self):
        self.img = make_pattern("ramp", 16, 16, 1, 8, seed=1)
        self.data, _ = encode_image(self.img, EncodeOptions(predictor=PRED_PAETH))

    def test_every_prefix_rejected(self):
        rejected = 0
        for cut in range(len(self.data) + 1):
            if cut == len(self.data):
                decode_bytes(self.data[:cut])  # full stream is valid
                continue
            with self.subTest(cut=cut):
                with self.assertRaises(IntImgError):
                    decode_bytes(self.data[:cut])
            rejected += 1
        self.assertGreater(rejected, 100)

    def test_every_single_byte_mutation_rejected(self):
        for pos in range(len(self.data)):
            mutated = bytearray(self.data)
            mutated[pos] ^= 0xFF
            with self.subTest(pos=pos):
                with self.assertRaises(IntImgError):
                    decode_bytes(bytes(mutated))

    def test_garbage_and_bad_magic(self):
        with self.assertRaises(IntImgError):
            decode_bytes(b"XXXX" + self.data[4:])
        with self.assertRaises(IntImgError):
            decode_bytes(b"")
        with self.assertRaises(IntImgError):
            decode_bytes(b"IIC1")  # magic only, no chunks

    def test_lie_about_chunk_length(self):
        import struct
        bad = bytearray(self.data)
        # HDR chunk length field lives at offset 8.
        struct.pack_into("<I", bad, 8, 0x100000)  # 1 MiB, beyond file
        with self.assertRaises(IntImgError):
            decode_bytes(bytes(bad))

    def test_trailing_garbage_rejected(self):
        with self.assertRaises(IntImgError):
            decode_bytes(self.data + b"\x00\x00\x00\x00\x01\x02\x03\x04")

    def test_wrong_raw_length_detected_before_encode_use(self):
        with self.assertRaises(IntImgError):
            load_raw_bytes(b"\x00" * 7, 4, 1, 1, 8)  # expects exactly 4 bytes
        # B=10, one LE sample in 2 bytes: 0xffff exceeds the 10-bit range.
        with self.assertRaises(IntImgError):
            load_raw_bytes(b"\xff\xff", 1, 1, 1, 10, packing="le")
        # A valid 10-bit value in the same 2-byte container loads fine.
        loaded = load_raw_bytes(b"\x00\x03", 1, 1, 1, 10, packing="le")
        self.assertEqual(loaded.samples, [0x0300])
        # Compact bit packing has its own expected byte count.
        with self.assertRaises(IntImgError):
            load_raw_bytes(b"\x00", 3, 1, 1, 8, packing="bits")  # 24 bits -> 3 bytes


class TestCLI(unittest.TestCase):
    def _run_cli(self, *args, cwd=ROOT):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "-m", "intimg.cli", *args],
            cwd=str(cwd), env=env, capture_output=True, text=True, timeout=120,
        )

    def test_encode_decode_info_roundtrip(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            raw = td / "frame.raw"
            iic = td / "frame.iic"
            rec = td / "rec.raw"
            img = make_pattern("interleaved", 40, 24, 3, 16, seed=77)
            raw.write_bytes(dump_raw_bytes(img, "le"))
            p = self._run_cli("encode", str(raw), str(iic), "-W", "40", "-H", "24",
                              "-C", "3", "-B", "16", "--predictor", "paeth",
                              "--block-rows", "6")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(iic.exists() and iic.stat().st_size > 0)
            p = self._run_cli("info", str(iic))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("segment overhead", p.stdout)
            self.assertIn("Paeth", p.stdout)
            p = self._run_cli("decode", str(iic), str(rec))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(rec.read_bytes(), dump_raw_bytes(img, "le"))

    def test_cli_rejects_truncated(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            iic = Path(td) / "x.iic"
            img = make_pattern("ramp", 12, 12, 1, 8)
            data, _ = encode_image(img)
            iic.write_bytes(data[: len(data) // 2])
            out = Path(td) / "o.raw"
            p = self._run_cli("decode", str(iic), str(out))
            self.assertNotEqual(p.returncode, 0)
            self.assertFalse(out.exists())

    def test_pattern_command(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "p.iic"
            p = self._run_cli("pattern", "adjacent", str(out), "-W", "16", "-H", "8",
                              "-C", "2", "-B", "12")
            self.assertEqual(p.returncode, 0, p.stderr)
            result = decode_bytes(out.read_bytes())
            self.assertEqual((result.image.width, result.image.height,
                              result.image.channels, result.image.bits), (16, 8, 2, 12))


class TestWebAPI(unittest.TestCase):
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

    def _post_json(self, route: str, obj: dict):
        req = urllib.request.Request(
            self.base + route, data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def _post_bytes(self, route: str, body: bytes, query: str = ""):
        url = self.base + route + (("?" + query) if query else "")
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/octet-stream"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_health_and_static_page(self):
        with urllib.request.urlopen(self.base + "/api/health", timeout=10) as r:
            health = json.loads(r.read())
        self.assertTrue(health["ok"])
        with urllib.request.urlopen(self.base + "/", timeout=10) as r:
            html = r.read().decode()
        self.assertIn("IIC1", html)
        with urllib.request.urlopen(self.base + "/app.js", timeout=10) as r:
            self.assertIn("api/encode", r.read().decode())

    def test_pattern_encode_compare_chunkcheck(self):
        status, pat = self._post_json("/api/pattern", {
            "name": "interleaved", "width": 32, "height": 20,
            "channels": 3, "bits": 16, "seed": 5})
        self.assertEqual(status, 200, pat)
        self.assertTrue(pat["ok"])
        status, enc = self._post_json("/api/encode", {
            **pat["spec"], "samples": pat["samples"],
            "predictor": "paeth", "entropy": "gr", "block_rows": 4})
        self.assertEqual(status, 200, enc)
        self.assertTrue(enc["ok"], enc)
        self.assertEqual(enc["stats"]["mismatches"], 0)
        self.assertEqual(enc["stats"]["max_abs_diff"], 0)
        self.assertTrue(enc["stats"]["crc_verified"])
        self.assertEqual(len(enc["reconstructed"]), len(pat["samples"]))
        self.assertEqual(enc["reconstructed"], pat["samples"])
        self.assertTrue(all(d == 0 for d in enc["diff"]))
        self.assertGreater(enc["report"]["block_count"], 1)
        # Segment rows sum to the declared total.
        self.assertEqual(sum(s["bytes"] for s in enc["report"]["segments"]),
                         enc["report"]["total_bytes"])
        iic = base64.b64decode(enc["iic_b64"])
        status, dec = self._post_bytes("/api/decode", iic)
        self.assertEqual(status, 200, dec)
        self.assertEqual(dec["samples"], pat["samples"])
        status, chk = self._post_bytes("/api/chunkcheck", iic,
                                       "sizes=1,2,3,7,64,4096")
        self.assertEqual(status, 200, chk)
        self.assertTrue(chk["all_ok"], chk)
        self.assertEqual(len(chk["checks"]), 6)

    def test_encode_error_surfaced(self):
        status, err = self._post_json("/api/encode", {
            "width": 4, "height": 4, "channels": 1, "bits": 8,
            "samples": [0] * 3})  # wrong count
        self.assertEqual(status, 400)
        self.assertFalse(err["ok"])
        self.assertIn("error", err)

    def test_decode_truncated_returns_400(self):
        img = make_pattern("ramp", 8, 8, 1, 8)
        data, _ = encode_image(img)
        status, err = self._post_bytes("/api/decode", data[:20])
        self.assertEqual(status, 400)
        self.assertFalse(err["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
