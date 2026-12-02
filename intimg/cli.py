"""Command line entry point for the IIC1 integer image codec.

Examples
--------
Encode a 16-bit 3-channel raw image (2 bytes/sample LE)::

    python -m intimg.cli encode frame.raw frame.iic \\
        --width 1920 --height 1080 --channels 3 --bits 16 \\
        --predictor paeth --entropy gr --block-rows 8

Decode and verify::

    python -m intimg.cli decode frame.iic frame.rec.raw

Inspect a stream (fields + per-segment bytes)::

    python -m intimg.cli info frame.iic

Run the pointwise/robustness verification suite::

    python -m intimg.cli selftest

Launch the graphical comparison/inspection window::

    python -m intimg.cli gui
"""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

from .codec import EncodeOptions, decode_bytes, encode_image
from .errors import IntImgError
from .model import (
    ENTROPY_ALIASES,
    LAYOUT_BY_NAME,
    PREDICTOR_BY_NAME,
    PREDICTOR_LABELS,
)
from .rawio import PATTERN_NAMES, dump_raw_file, load_raw_file, make_pattern


def _options_from_args(args: argparse.Namespace) -> EncodeOptions:
    return EncodeOptions(
        predictor=PREDICTOR_BY_NAME[args.predictor],
        entropy=ENTROPY_ALIASES[args.entropy],
        block_rows=args.block_rows,
    )


def _cmd_encode(args: argparse.Namespace) -> int:
    layout = LAYOUT_BY_NAME[args.layout]
    image = load_raw_file(
        args.input,
        width=args.width,
        height=args.height,
        channels=args.channels,
        bits=args.bits,
        layout=layout,
        packing=args.packing,
    )
    options = _options_from_args(args)
    data, report = encode_image(image, options)
    Path(args.output).write_bytes(data)
    print(f"encoded {args.input} -> {args.output}")
    print(
        f"  image        : {report.width}x{report.height} C={report.channels} "
        f"B={report.bits} layout={report.layout} "
        f"predictor={report.predictor_name} entropy={report.entropy_name} "
        f"blocks={report.block_count}"
    )
    print(
        f"  raw bytes    : {report.raw_reference_bytes:,}  "
        f"iic bytes: {report.total_bytes:,}  "
        f"ratio: {report.compression_ratio:.3f}x  "
        f"entropy: {report.entropy_bits_per_sample:.2f} bits/sample"
    )
    print(f"  encode time  : {report.encode_seconds:.3f}s")
    return 0


def _cmd_decode(args: argparse.Namespace) -> int:
    data = Path(args.input).read_bytes()
    result = decode_bytes(data)
    image = result.image
    out_bytes = dump_raw_file(image, args.output, packing=args.packing)
    h = result.header
    print(f"decoded {args.input} -> {args.output}")
    print(
        f"  stream       : v{h['version']} {image.width}x{image.height} "
        f"C={image.channels} B={image.bits} layout={image.layout} "
        f"predictor={h['predictor']} entropy={h['entropy']} "
        f"blocks={len(result.blocks)}"
    )
    print(f"  content CRC  : verified (0x{zlib_crc_hint(result)})")
    print(f"  raw written  : {out_bytes:,} bytes ({args.packing} encoding)")
    print(f"  decode time  : {result.decode_seconds:.3f}s")
    return 0


def zlib_crc_hint(result) -> str:
    import zlib

    crc = 0
    for v in result.image.samples:
        crc = zlib.crc32(v.to_bytes(result.image.sample_bytes, "little"), crc)
    return f"{crc & 0xFFFFFFFF:08x}"


def _cmd_info(args: argparse.Namespace) -> int:
    data = Path(args.input).read_bytes()
    result = decode_bytes(data)  # full validation + CRC before reporting
    r = result.report_dict()
    print(f"IIC1 stream: {args.input} ({len(data):,} bytes)")
    print(f"  version      : {r['version']}")
    print(f"  dimensions   : {r['width']} x {r['height']}")
    print(f"  channels     : {r['channels']}")
    print(f"  sample bits  : {r['bits']}")
    print(f"  row organiz. : {r['layout_name']} (layout={r['layout']})")
    print(f"  predictor    : {r['predictor_name']} (mode={r['predictor']})"
          f" · {PREDICTOR_LABELS.get(r['predictor'], '')}")
    print(f"  entropy      : {r['entropy_name']} (mode={r['entropy']})")
    print(f"  block rows   : {r['block_rows']} (blocks={r['block_count']})")
    print(f"  content CRC  : verified")
    print()
    print("  segment overhead:")
    print(f"    {'segment':<28} {'bytes':>12}   note")
    for seg in result.segments:
        print(f"    {seg.name:<28} {seg.bytes:>12,}   {seg.note}")
    accounted = sum(s.bytes for s in result.segments)
    print(f"    {'TOTAL':<28} {accounted:>12,}")
    if result.blocks:
        print()
        print("  blocks:")
        print(f"    {'#':>3} {'y0':>8} {'rows':>5} {'k':>3} {'seedB':>8} "
              f"{'entB':>9} {'symbols':>10}")
        for b in result.blocks:
            print(f"    {b.index:>3} {b.y0:>8} {b.row_count:>5} {b.k:>3} "
                  f"{b.seed_bytes:>8,} {b.entropy_bytes:>9,} {b.symbols:>10,}")
    return 0


def _cmd_pattern(args: argparse.Namespace) -> int:
    image = make_pattern(
        args.pattern, args.width, args.height, args.channels, args.bits, args.seed
    )
    options = EncodeOptions(
        predictor=PREDICTOR_BY_NAME[args.predictor],
        entropy=ENTROPY_ALIASES[args.entropy],
        block_rows=args.block_rows,
    )
    data, report = encode_image(image, options)
    Path(args.output).write_bytes(data)
    print(f"generated pattern {args.pattern!r} -> {args.output}")
    print(
        f"  {report.width}x{report.height} C={report.channels} B={report.bits} "
        f"iic={report.total_bytes:,}B raw={report.raw_reference_bytes:,}B "
        f"ratio={report.compression_ratio:.3f}x"
    )
    return 0


def _cmd_selftest(args: argparse.Namespace) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    tests_dir = repo_root / "tests"
    if not tests_dir.is_dir():
        print(f"tests directory not found: {tests_dir}", file=sys.stderr)
        return 2
    loader = unittest.TestLoader()
    suite = loader.discover(str(tests_dir), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=args.verbosity)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


def _cmd_gui(args: argparse.Namespace) -> int:
    from .webapp import serve

    serve(host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="intimg",
        description="IIC1 lossless compressor for high bit-depth integer images",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_enc = sub.add_parser("encode", help="encode a raw integer image to .iic")
    p_enc.add_argument("input", help="raw input file")
    p_enc.add_argument("output", help="output .iic file")
    p_enc.add_argument("-W", "--width", type=int, required=True)
    p_enc.add_argument("-H", "--height", type=int, required=True)
    p_enc.add_argument("-C", "--channels", type=int, default=1)
    p_enc.add_argument("-B", "--bits", type=int, required=True,
                       help="sample bit width 1..64")
    p_enc.add_argument("--layout", choices=sorted(LAYOUT_BY_NAME), default="pixel")
    p_enc.add_argument("--packing", choices=("le", "bits"), default="le",
                       help="raw sample packing (default: per-sample LE bytes)")
    p_enc.add_argument("--predictor", choices=sorted(PREDICTOR_BY_NAME),
                        default="paeth")
    p_enc.add_argument("--entropy", choices=("gr", "raw"), default="gr")
    p_enc.add_argument("--block-rows", type=int, default=8)
    p_enc.set_defaults(func=_cmd_encode)

    p_dec = sub.add_parser("decode", help="decode an .iic stream to raw")
    p_dec.add_argument("input")
    p_dec.add_argument("output")
    p_dec.add_argument("--packing", choices=("le", "bits"), default="le")
    p_dec.set_defaults(func=_cmd_decode)

    p_info = sub.add_parser("info", help="print stream fields and segment stats")
    p_info.add_argument("input")
    p_info.set_defaults(func=_cmd_info)

    p_pat = sub.add_parser("pattern", help="generate a built-in pattern as .iic")
    p_pat.add_argument("pattern", choices=PATTERN_NAMES)
    p_pat.add_argument("output")
    p_pat.add_argument("-W", "--width", type=int, default=64)
    p_pat.add_argument("-H", "--height", type=int, default=64)
    p_pat.add_argument("-C", "--channels", type=int, default=3)
    p_pat.add_argument("-B", "--bits", type=int, default=16)
    p_pat.add_argument("--seed", type=int, default=12345)
    p_pat.add_argument("--predictor", choices=sorted(PREDICTOR_BY_NAME),
                       default="paeth")
    p_pat.add_argument("--entropy", choices=("gr", "raw"), default="gr")
    p_pat.add_argument("--block-rows", type=int, default=8)
    p_pat.set_defaults(func=_cmd_pattern)

    p_self = sub.add_parser("selftest", help="run codec verification test suite")
    p_self.add_argument("-v", "--verbosity", type=int, default=2)
    p_self.set_defaults(func=_cmd_selftest)

    p_gui = sub.add_parser("gui", help="launch the graphical comparison window")
    p_gui.add_argument("--host", default="127.0.0.1")
    p_gui.add_argument("--port", type=int, default=8765)
    p_gui.add_argument("--no-browser", action="store_true",
                       help="do not attempt to open a browser")
    p_gui.set_defaults(func=_cmd_gui)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except IntImgError as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
