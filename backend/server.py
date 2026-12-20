"""StubbleTrace local dev server.

Runs the exact AWS Lambda attribution & ingestion logic locally so the app
works out-of-the-box with zero external dependencies (`python3 backend/server.py`).
Caches Open-Meteo snapshots for 5 minutes so What-If slider updates feel instant.
"""

from __future__ import annotations

import json
import os
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
LAMBDA_DIR = ROOT / "aws" / "lambda"
FRONTEND_DIR = ROOT / "frontend"

sys.path.insert(0, str(LAMBDA_DIR))

from attribution_handler import compute_attribution  # noqa: E402
from ingest_handler import collect_snapshot  # noqa: E402

_CACHE: dict = {"snapshot": None, "fetched_at": 0.0}
CACHE_TTL_SECONDS = 300


def get_cached_snapshot(force: bool = False) -> dict:
    now = time.time()
    if force or _CACHE["snapshot"] is None or (now - _CACHE["fetched_at"]) > CACHE_TTL_SECONDS:
        _CACHE["snapshot"] = collect_snapshot()
        _CACHE["fetched_at"] = now
    return _CACHE["snapshot"]


class StubbleTraceHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND_DIR), **kwargs)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self._send_json({"ok": True, "service": "stubbletrace-aws"})

        if parsed.path == "/api/attribution":
            qs = parse_qs(parsed.query)
            force = qs.get("refresh", ["0"])[0] == "1"
            snapshot = get_cached_snapshot(force=force)
            overrides = {}
            for key in ("wind_dir_deg", "wind_speed_kmh", "stubble_pct_cut", "construction_pct_cut", "traffic_pct_cut"):
                if key in qs and qs[key][0] != "":
                    try:
                        overrides[key] = float(qs[key][0])
                    except ValueError:
                        pass
            attribution = compute_attribution(snapshot, overrides)
            return self._send_json({**snapshot, "attribution": attribution})

        if parsed.path == "/" or parsed.path == "":
            self.path = "/index.html"
        return super().do_GET()

    def log_message(self, format: str, *args) -> None:
        sys.stderr.write(f"[StubbleTrace] {self.address_string()} - {format % args}\n")


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), StubbleTraceHandler)
    print(f"StubbleTrace running at http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")


if __name__ == "__main__":
    main()
