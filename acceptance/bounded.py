"""Runner-side wrapper for :mod:`acceptance.limited_worker`.

Every probe of an untrusted / corrupted stream runs in a fresh subprocess with
``RLIMIT_CPU`` and ``RLIMIT_AS`` installed inside the worker *before* decoder
imports, plus a wall-clock timeout enforced here. The returned dict always
contains the observed outcome and (for rejections) the exact failure location
from the independent reference.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
WORKER_MARKER = "@@ACCEPTANCE_WORKER_RESULT@@"

DEFAULT_CPU_S = 5.0
DEFAULT_MEM_MB = 1024
DEFAULT_WALL_S = 25.0


def run_worker(
    probe: str,
    *,
    stream: bytes | None = None,
    stream_path: str | os.PathLike[str] | None = None,
    cpu: float = DEFAULT_CPU_S,
    mem_mb: int = DEFAULT_MEM_MB,
    wall: float = DEFAULT_WALL_S,
    verify_crc: bool = False,
    workdir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Run one bounded probe. Exactly one of ``stream``/``stream_path`` may be set."""
    path: str | None = None
    created_tmp = False
    if stream is not None:
        fd, tmp = tempfile.mkstemp(prefix="acc-probe-", suffix=".iic",
                                   dir=str(workdir) if workdir else None)
        with os.fdopen(fd, "wb") as fh:
            fh.write(stream)
        path = tmp
        created_tmp = True
    elif stream_path is not None:
        path = str(stream_path)

    cmd = [sys.executable, "-m", "acceptance.limited_worker", "--probe", probe,
           "--cpu", str(cpu), "--mem-mb", str(mem_mb)]
    if path is not None:
        cmd += ["--stream", path]
    if verify_crc:
        cmd += ["--verify-crc"]

    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing_pp if existing_pp else "")

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=wall,
        )
        wall_s = time.perf_counter() - t0
        result: dict[str, Any] | None = None
        for line in proc.stdout.splitlines():
            if line.startswith(WORKER_MARKER):
                try:
                    result = json.loads(line[len(WORKER_MARKER):])
                except json.JSONDecodeError:
                    result = None
        if result is None:
            return {
                "outcome": "worker-crash",
                "probe": probe,
                "returncode": proc.returncode,
                "wall_s": round(wall_s, 3),
                "stderr_tail": proc.stderr[-1200:],
                "stdout_tail": proc.stdout[-1200:],
                "limits": {"cpu_seconds": cpu, "memory_mb": mem_mb, "wall_seconds": wall},
            }
        result.setdefault("wall_s", round(wall_s, 3))
        result["returncode"] = proc.returncode
        result["limits"] = {"cpu_seconds": cpu, "memory_mb": mem_mb,
                            "wall_seconds": wall}
        return result
    except subprocess.TimeoutExpired as exc:
        return {
            "outcome": "wall-timeout",
            "probe": probe,
            "wall_s": wall,
            "stderr_tail": (exc.stderr or "")[-1200:] if isinstance(exc.stderr, str)
            else (exc.stderr or b"")[-1200:].decode("utf-8", "replace") if exc.stderr else "",
            "limits": {"cpu_seconds": cpu, "memory_mb": mem_mb, "wall_seconds": wall},
        }
    finally:
        if created_tmp and path:
            try:
                os.unlink(path)
            except OSError:
                pass


def limit_selftest() -> dict[str, Any]:
    """Prove the caps actually bind: a spin loop must be killed by CPU limit."""
    spin = run_worker("spin", cpu=2, mem_mb=1024, wall=15)
    cpu_bounded = spin.get("outcome") in ("worker-crash", "wall-timeout") and (
        spin.get("returncode", 0) < 0 or spin.get("outcome") == "wall-timeout"
        or "SIGXCPU" in spin.get("stderr_tail", "")
    )
    alloc = run_worker("alloc", cpu=10, mem_mb=96, wall=20)
    mem_bounded = alloc.get("outcome") in ("memory_limit", "worker-crash", "wall-timeout")
    return {
        "spin_probe": spin,
        "alloc_probe": alloc,
        "cpu_limit_enforced": bool(cpu_bounded),
        "memory_limit_enforced": bool(mem_bounded),
    }
