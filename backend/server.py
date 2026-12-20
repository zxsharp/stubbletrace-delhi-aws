"""StubbleTrace local production-mirror server.

Runs the exact AWS Lambda ingestion, attribution, GRAP playbook, and alerts
handlers locally with zero external dependencies (`python3 backend/server.py`).
Caches Open-Meteo snapshots for 5 minutes so interactive slider & 48h timeline
scrubbing respond instantaneously.
"""

from __future__ import annotations

import csv
import io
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

from alerts_handler import get_grap_playbook, save_subscription  # noqa: E402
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
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_csv(self, filename: str, csv_text: str) -> None:
        raw = csv_text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        if parsed.path == "/api/health":
            return self._send_json({
                "ok": True,
                "service": "stubbletrace-aws",
                "version": "1.2.0",
                "cache_age_s": round(time.time() - _CACHE["fetched_at"], 1) if _CACHE["snapshot"] else None,
            })

        if parsed.path == "/api/grap-playbook":
            try:
                aqi = int(qs.get("aqi", ["300"])[0])
            except ValueError:
                aqi = 300
            return self._send_json(get_grap_playbook(aqi))

        if parsed.path == "/api/attribution":
            force = qs.get("refresh", ["0"])[0] == "1"
            snapshot = get_cached_snapshot(force=force)
            overrides: dict = {}
            if "station_id" in qs and qs["station_id"][0]:
                overrides["station_id"] = qs["station_id"][0]
            if "hour_index" in qs and qs["hour_index"][0] != "":
                try:
                    overrides["hour_index"] = int(qs["hour_index"][0])
                except ValueError:
                    pass
            for key in ("wind_dir_deg", "wind_speed_kmh", "stubble_pct_cut", "construction_pct_cut", "traffic_pct_cut"):
                if key in qs and qs[key][0] != "":
                    try:
                        overrides[key] = float(qs[key][0])
                    except ValueError:
                        pass
            attribution = compute_attribution(snapshot, overrides)
            playbook = get_grap_playbook(attribution["ncr_summary"]["simulated_aqi"])
            return self._send_json({**snapshot, "attribution": attribution, "grap_playbook": playbook})

        if parsed.path == "/api/export/json":
            snapshot = get_cached_snapshot()
            attribution = compute_attribution(snapshot, {})
            return self._send_json({**snapshot, "attribution": attribution})

        if parsed.path == "/api/export/csv":
            snapshot = get_cached_snapshot()
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["station_id", "name", "zone", "aqi", "category", "grap_stage", "pm25", "pm10", "no2", "so2", "co", "dust", "wind_speed_kmh", "wind_dir_deg", "boundary_layer_m", "fetched_at"])
            for s in snapshot.get("stations", []):
                writer.writerow([
                    s["id"], s["name"], s["zone"], s["aqi"], s["category"], s["grap_stage"],
                    s["pm25"], s["pm10"], s["no2"], s["so2"], s["co"], s["dust"],
                    s["wind_speed_kmh"], s["wind_dir_deg"], s["boundary_layer_m"], snapshot.get("fetched_at", ""),
                ])
            return self._send_csv("stubbletrace-delhi-ncr.csv", buf.getvalue())

        if parsed.path == "/" or parsed.path == "":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/alerts/subscribe":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                payload = json.loads(raw)
                res = save_subscription(payload)
                return self._send_json(res, status=201)
            except ValueError as exc:
                return self._send_json({"ok": False, "error": str(exc)}, status=400)
            except Exception as exc:
                return self._send_json({"ok": False, "error": f"Server error: {exc}"}, status=500)
        return self._send_json({"ok": False, "error": "Not found"}, status=404)

    def log_message(self, format: str, *args) -> None:
        sys.stderr.write(f"[StubbleTrace] {self.address_string()} - {format % args}\n")


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), StubbleTraceHandler)
    print(f"StubbleTrace v1.2 running at http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")


if __name__ == "__main__":
    main()
