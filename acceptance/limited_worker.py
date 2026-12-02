"""Subprocess worker: decode one (possibly corrupted) stream under hard limits.

Run as ``python -m acceptance.limited_worker --probe ref --stream x.iic ...``.
The rlimits are installed *before* the decoder packages are imported, so a
malicious/truncated stream cannot run away with CPU or address space. The
worker prints exactly one JSON result object on stdout.
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time


def install_limits(cpu_seconds: float, memory_mb: int) -> None:
    cpu = max(1, int(cpu_seconds))
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 2))
    except (ValueError, OSError):
        pass
    if memory_mb and memory_mb > 0:
        mem_bytes = memory_mb * 1024 * 1024
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        except (ValueError, OSError):
            pass


def _rusage_maxrss_kb() -> int:
    try:
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except Exception:
        return -1


def run_ref(path: str, verify_crc: bool) -> dict:
    from acceptance.reference import IndependentDecoder, RefError

    data = open(path, "rb").read()
    started = time.perf_counter()
    try:
        result = IndependentDecoder(data).decode_all(verify_content_crc=verify_crc)
        return {
            "outcome": "decoded",
            "probe": "ref",
            "elapsed_s": round(time.perf_counter() - started, 6),
            "sample_count": len(result.grid),
            "content_crc_ok": result.content_crc_ok,
            "block_count": len(result.traces),
            "max_rss_kb": _rusage_maxrss_kb(),
        }
    except RefError as exc:
        return {
            "outcome": "rejected",
            "probe": "ref",
            "elapsed_s": round(time.perf_counter() - started, 6),
            "error": exc.location(),
            "max_rss_kb": _rusage_maxrss_kb(),
        }
    except MemoryError:
        return {"outcome": "memory_limit", "probe": "ref",
                "error": {"error_type": "MemoryError", "message": "address-space limit hit"},
                "max_rss_kb": _rusage_maxrss_kb()}


def run_main(path: str) -> dict:
    from intimg.codec import decode_bytes
    from intimg.errors import IntImgError

    data = open(path, "rb").read()
    started = time.perf_counter()
    try:
        result = decode_bytes(data)
        return {
            "outcome": "decoded",
            "probe": "main",
            "elapsed_s": round(time.perf_counter() - started, 6),
            "sample_count": len(result.image.samples),
            "crc_verified": result.crc_verified,
            "max_rss_kb": _rusage_maxrss_kb(),
        }
    except IntImgError as exc:
        return {
            "outcome": "rejected",
            "probe": "main",
            "elapsed_s": round(time.perf_counter() - started, 6),
            "error": {"error_type": type(exc).__name__, "message": str(exc)},
            "max_rss_kb": _rusage_maxrss_kb(),
        }
    except MemoryError:
        return {"outcome": "memory_limit", "probe": "main",
                "error": {"error_type": "MemoryError", "message": "address-space limit hit"},
                "max_rss_kb": _rusage_maxrss_kb()}


def run_spin(cpu_seconds: float) -> dict:
    started = time.perf_counter()
    deadline = started + max(1.0, cpu_seconds + 5)
    x = 0
    while time.perf_counter() < deadline:
        for _ in range(1_000_000):
            x = (x * 1103515245 + 12345) & 0x7FFFFFFF
    return {"outcome": "completed-unexpectedly", "probe": "spin",
            "elapsed_s": round(time.perf_counter() - started, 6),
            "x": x, "max_rss_kb": _rusage_maxrss_kb()}


def run_alloc(memory_mb: int) -> dict:
    chunks = []
    total = 0
    try:
        while True:
            chunks.append(bytearray(4 * 1024 * 1024))
            total += 4
            if total > memory_mb * 2:
                break
    except MemoryError:
        return {"outcome": "memory_limit", "probe": "alloc",
                "allocated_mb": total, "max_rss_kb": _rusage_maxrss_kb()}
    return {"outcome": "allocated-past-cap", "probe": "alloc",
            "allocated_mb": total, "max_rss_kb": _rusage_maxrss_kb()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", required=True, choices=["ref", "main", "spin", "alloc"])
    ap.add_argument("--stream")
    ap.add_argument("--cpu", type=float, default=5.0)
    ap.add_argument("--mem-mb", type=int, default=768)
    ap.add_argument("--verify-crc", action="store_true")
    args = ap.parse_args(argv)

    install_limits(args.cpu, args.mem_mb)

    if args.probe == "ref":
        if not args.stream:
            print(json.dumps({"outcome": "worker-error", "message": "--stream required"}))
            return 2
        result = run_ref(args.stream, args.verify_crc)
    elif args.probe == "main":
        if not args.stream:
            print(json.dumps({"outcome": "worker-error", "message": "--stream required"}))
            return 2
        result = run_main(args.stream)
    elif args.probe == "spin":
        result = run_spin(args.cpu)
    else:
        result = run_alloc(args.mem_mb)

    result["limits"] = {"cpu_seconds": args.cpu, "memory_mb": args.mem_mb}
    print("@@ACCEPTANCE_WORKER_RESULT@@" + json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
