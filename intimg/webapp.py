"""Local web GUI / inspection server for the IIC1 integer codec.

The server uses only the Python standard library and serves the static
comparison/inspection page plus JSON APIs that run the real codec in-process:

* ``POST /api/pattern``  - generate a deterministic test pattern
* ``POST /api/encode``   - encode samples, decode the stream, return
                           reconstructed samples and per-sample differences
* ``POST /api/decode``   - decode an uploaded .iic stream (inspection page)
* ``POST /api/chunkcheck`` - decode one stream through several input chunkings
* ``GET  /api/regression-cases`` - list acceptance regression cases openable
                                   from the comparison window
* ``POST /api/regression-load`` - load one regression case image + options
* ``POST /api/acceptance-verify`` - independent reference re-decode of a GUI
                                     produced stream with stage/anomaly report
* ``POST /api/acceptance-suite`` - run the in-process acceptance suite summary

Launch with ``python -m intimg.cli gui`` or ``python run_gui.py``.
"""

from __future__ import annotations

import base64
import json
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from . import __version__
from .codec import (
    EncodeOptions,
    decode_bytes,
    decode_chunks,
    encode_image,
)
from .errors import IntImgError
from .model import ENTROPY_ALIASES, LAYOUT_BY_NAME, PREDICTOR_BY_NAME, Image
from .rawio import make_pattern

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY_BYTES = 256 * 1024 * 1024

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}

_STATIC_FILES = {"index.html", "app.js", "styles.css", "favicon.svg"}


def _coerce_mode(value, mapping: dict[str, int], default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise IntImgError("mode must be a string name or integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        key = value.strip().lower()
        if key in mapping:
            return mapping[key]
        try:
            return int(key)
        except ValueError:
            raise IntImgError(f"unknown mode {value!r}")
    raise IntImgError(f"invalid mode value {value!r}")


def _image_from_payload(payload: dict) -> Image:
    try:
        width = int(payload["width"])
        height = int(payload["height"])
        channels = int(payload["channels"])
        bits = int(payload["bits"])
    except (KeyError, TypeError, ValueError) as exc:
        raise IntImgError(f"missing or invalid image dimensions: {exc}")
    layout_value = payload.get("layout", "pixel")
    if isinstance(layout_value, str):
        layout = LAYOUT_BY_NAME.get(layout_value.strip().lower())
        if layout is None:
            raise IntImgError(f"unknown layout {layout_value!r}")
    else:
        layout = int(layout_value)
    samples = payload.get("samples")
    if not isinstance(samples, list):
        raise IntImgError("'samples' must be a JSON array of integers")
    try:
        image = Image(
            width=width, height=height, channels=channels, bits=bits,
            layout=layout, samples=[int(v) for v in samples],
        )
    except ValueError as exc:
        raise IntImgError(str(exc))
    image.validate_values()
    return image


def _encode_payload(payload: dict) -> dict:
    image = _image_from_payload(payload)
    options = EncodeOptions(
        predictor=_coerce_mode(payload.get("predictor"), PREDICTOR_BY_NAME, 3),
        entropy=_coerce_mode(payload.get("entropy"), ENTROPY_ALIASES, 0),
        block_rows=int(payload.get("block_rows", 8)),
    )
    data, report = encode_image(image, options)
    result = decode_bytes(data)
    recon = result.image.samples
    if len(recon) != len(image.samples):
        raise IntImgError("decoded sample count mismatch")
    mismatches = 0
    max_abs = 0
    abs_sum = 0
    diffs = [0] * len(image.samples)
    for i, (orig, rec) in enumerate(zip(image.samples, recon)):
        d = orig - rec
        diffs[i] = d
        if d != 0:
            mismatches += 1
        ad = abs(d)
        if ad > max_abs:
            max_abs = ad
        abs_sum += ad
    return {
        "ok": True,
        "report": report.to_dict(),
        "decoded_report": result.report_dict(),
        "reconstructed": recon,
        "diff": diffs,
        "stats": {
            "sample_count": len(image.samples),
            "mismatches": mismatches,
            "max_abs_diff": max_abs,
            "mean_abs_diff": round(abs_sum / len(image.samples), 6) if image.samples else 0.0,
            "crc_verified": result.crc_verified,
        },
        "iic_b64": base64.b64encode(data).decode("ascii"),
        "iic_bytes": len(data),
    }


def _pattern_payload(payload: dict) -> dict:
    name = str(payload.get("name", "ramp"))
    image = make_pattern(
        name=name,
        width=int(payload.get("width", 64)),
        height=int(payload.get("height", 64)),
        channels=int(payload.get("channels", 3)),
        bits=int(payload.get("bits", 16)),
        seed=int(payload.get("seed", 12345)),
    )
    return {
        "ok": True,
        "spec": {
            "width": image.width,
            "height": image.height,
            "channels": image.channels,
            "bits": image.bits,
            "layout": image.layout,
        },
        "samples": image.samples,
    }


def _decode_body(body: bytes) -> dict:
    result = decode_bytes(body)
    return {
        "ok": True,
        "report": result.report_dict(),
        "samples": result.image.samples,
        "spec": {
            "width": result.image.width,
            "height": result.image.height,
            "channels": result.image.channels,
            "bits": result.image.bits,
            "layout": result.image.layout,
        },
    }


def _acceptance_service():
    try:
        from acceptance import service as acceptance_service
    except ImportError as exc:  # pragma: no cover - acceptance layer ships in repo
        raise IntImgError(f"independent acceptance layer unavailable: {exc}") from exc
    return acceptance_service


def _chunkcheck_body(body: bytes, query: dict[str, list[str]]) -> dict:
    raw_sizes = query.get("sizes", ["1,2,3,7,16,64,256,4096"])[0]
    sizes = [int(s) for s in raw_sizes.split(",") if s.strip()]
    if not sizes or any(s < 1 for s in sizes):
        raise IntImgError("chunk sizes must be positive integers")
    baseline = decode_bytes(body)
    base_samples = baseline.image.samples
    checks = []
    for size in sizes:
        try:
            results = decode_chunks(body, [size])
            decoded = results[size].image
            ok = (
                decoded.width == baseline.image.width
                and decoded.height == baseline.image.height
                and decoded.channels == baseline.image.channels
                and decoded.bits == baseline.image.bits
                and decoded.layout == baseline.image.layout
                and decoded.samples == base_samples
            )
            checks.append({"chunk_size": size, "ok": ok,
                           "sample_count": len(decoded.samples)})
        except IntImgError as exc:
            checks.append({"chunk_size": size, "ok": False, "error": str(exc)})
    return {"ok": True, "checks": checks,
            "all_ok": all(c["ok"] for c in checks)}


class _Handler(BaseHTTPRequestHandler):
    server_version = f"IIC1GUI/{__version__}"

    def log_message(self, fmt: str, *args) -> None:  # quiet unless enabled
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    # -- helpers --------------------------------------------------------- #
    def _send_json(self, obj: dict, status: int = 200) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, exc: Exception) -> None:
        self._send_json(
            {"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}},
            status=status,
        )

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise IntImgError("invalid Content-Length")
        if length < 0:
            raise IntImgError("invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise IntImgError(f"request body exceeds {MAX_BODY_BYTES} bytes limit")
        body = self.rfile.read(length) if length else b""
        if len(body) != length:
            raise IntImgError("request body truncated")
        return body

    def _serve_static(self, name: str) -> None:
        if name == "/" or name == "":
            name = "index.html"
        if name not in _STATIC_FILES:
            self._send_error_json(404, IntImgError("not found"))
            return
        path = STATIC_DIR / name
        try:
            data = path.read_bytes()
        except OSError:
            self._send_error_json(404, IntImgError("static asset missing"))
            return
        ctype = _CONTENT_TYPES.get(path.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if name == "index.html":
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # -- routing --------------------------------------------------------- #
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html", "/app.js", "/styles.css", "/favicon.svg"):
            self._serve_static(path.lstrip("/") or "index.html")
            return
        if path == "/api/health":
            self._send_json({"ok": True, "service": "iic1-gui", "version": __version__})
            return
        if path == "/api/regression-cases":
            self._send_json(_acceptance_service().list_gui_cases())
            return
        self._send_error_json(404, IntImgError(f"unknown route {path}"))

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_body()
            if path == "/api/pattern":
                payload = json.loads(body.decode("utf-8") or "{}")
                self._send_json(_pattern_payload(payload))
            elif path == "/api/encode":
                payload = json.loads(body.decode("utf-8") or "{}")
                self._send_json(_encode_payload(payload))
            elif path == "/api/decode":
                self._send_json(_decode_body(body))
            elif path == "/api/chunkcheck":
                query = parse_qs(parsed.query)
                self._send_json(_chunkcheck_body(body, query))
            elif path == "/api/regression-load":
                payload = json.loads(body.decode("utf-8") or "{}")
                case_id = str(payload.get("case_id", ""))
                if not case_id:
                    raise IntImgError("case_id is required")
                self._send_json(_acceptance_service().load_gui_case(case_id))
            elif path == "/api/acceptance-verify":
                payload = json.loads(body.decode("utf-8") or "{}")
                case_id = payload.get("case_id")
                if case_id is not None:
                    case_id = str(case_id)
                self._send_json(_acceptance_service().verify_interactive(
                    case_id, str(payload.get("iic_b64", ""))))
            elif path == "/api/acceptance-suite":
                payload = json.loads(body.decode("utf-8") or "{}") if body else {}
                quick = bool(payload.get("quick", True))
                self._send_json(_acceptance_service().run_suite_summary(quick=quick))
            else:
                self._send_error_json(404, IntImgError(f"unknown route {path}"))
        except IntImgError as exc:
            self._send_error_json(400, exc)
        except KeyError as exc:
            self._send_error_json(400, IntImgError(f"unknown acceptance case {exc}"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._send_error_json(400, IntImgError(f"invalid JSON request: {exc}"))
        except ValueError as exc:
            self._send_error_json(400, IntImgError(str(exc)))
        except Exception as exc:  # surface unexpected failures in the UI
            traceback.print_exc()
            self._send_error_json(500, exc)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    verbose = False  # type: ignore[assignment]


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    if not (1 <= port <= 65535):
        raise IntImgError(f"invalid port {port}")
    server = _Server((host, port), _Handler)
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    print("IIC1 integer image compression GUI")
    print(f"  graphical entry : {url}")
    print("  API health      : " + url + "api/health")
    print("  press Ctrl+C to stop")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping server")
    finally:
        server.server_close()


if __name__ == "__main__":
    serve()
