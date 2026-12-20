"""Automated unit tests for StubbleTrace core attribution, AQI, GRAP & alerts logic."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "aws" / "lambda"))

from alerts_handler import get_grap_playbook, save_subscription  # noqa: E402
from attribution_handler import compass_label, compute_attribution  # noqa: E402
from ingest_handler import aqi_category, fallback_snapshot, pm25_to_india_aqi  # noqa: E402


class TestStubbleTrace(unittest.TestCase):
    def test_cpcb_aqi_breakpoints(self) -> None:
        self.assertEqual(pm25_to_india_aqi(0), 0)
        self.assertEqual(pm25_to_india_aqi(30), 50)
        self.assertTrue(200 <= pm25_to_india_aqi(90) <= 201)
        self.assertTrue(300 <= pm25_to_india_aqi(120) <= 301)
        self.assertTrue(pm25_to_india_aqi(260) >= 400)

    def test_aqi_category_grap_mapping(self) -> None:
        self.assertEqual(aqi_category(180)["grap"], "Advisory")
        self.assertEqual(aqi_category(250)["grap"], "GRAP Stage I")
        self.assertEqual(aqi_category(350)["grap"], "GRAP Stage II")
        self.assertEqual(aqi_category(420)["grap"], "GRAP Stage III")
        self.assertEqual(aqi_category(480)["grap"], "GRAP Stage IV")

    def test_compass_labels(self) -> None:
        self.assertEqual(compass_label(0), "N")
        self.assertEqual(compass_label(90), "E")
        self.assertEqual(compass_label(180), "S")
        self.assertEqual(compass_label(225), "SW")
        self.assertEqual(compass_label(315), "NW")

    def test_sources_sum_near_100_and_wind_shift_changes_stubble(self) -> None:
        snap = fallback_snapshot()
        snap["fires"] = {
            "total_hotspots": 300,
            "clusters": [
                {"name": "Sangrur", "lat": 30.25, "lon": 75.84, "hotspots": 150, "bearing_from_delhi": 324.0},
                {"name": "Bathinda", "lat": 30.21, "lon": 74.95, "hotspots": 150, "bearing_from_delhi": 308.0},
            ],
        }
        nw = compute_attribution(snap, {"wind_dir_deg": 320, "wind_speed_kmh": 14})
        se = compute_attribution(snap, {"wind_dir_deg": 135, "wind_speed_kmh": 14})

        total_pct = sum(s["percent"] for s in nw["sources"])
        self.assertAlmostEqual(total_pct, 100.0, delta=0.5)

        stubble_nw = next(s["percent"] for s in nw["sources"] if "Crop" in s["name"])
        stubble_se = next(s["percent"] for s in se["sources"] if "Crop" in s["name"])
        self.assertGreater(stubble_nw, stubble_se)

    def test_policy_cuts_reduce_simulated_aqi(self) -> None:
        snap = fallback_snapshot()
        snap["fires"] = {"total_hotspots": 100, "clusters": [{"name": "Patiala", "hotspots": 100, "bearing_from_delhi": 335.0}]}
        base = compute_attribution(snap, {})
        cut = compute_attribution(snap, {"stubble_pct_cut": 80, "traffic_pct_cut": 60, "construction_pct_cut": 50})
        self.assertLess(cut["ncr_summary"]["simulated_aqi"], base["ncr_summary"]["baseline_aqi"])

    def test_per_station_and_hour_index(self) -> None:
        snap = fallback_snapshot()
        snap["fires"] = {"total_hotspots": 0, "clusters": []}
        res = compute_attribution(snap, {"station_id": "anand-vihar", "hour_index": 5})
        self.assertEqual(res["ncr_summary"]["station_id"], "anand-vihar")
        self.assertEqual(res["ncr_summary"]["station_name"], "Anand Vihar")
        self.assertNotEqual(res["ncr_summary"]["selected_timestamp"], "Live")

    def test_grap_playbook_and_alert_validation(self) -> None:
        pb = get_grap_playbook(415)
        self.assertEqual(pb["stage"], "GRAP Stage III")
        self.assertGreater(len(pb["authority_actions"]), 0)
        with self.assertRaises(ValueError):
            save_subscription({"channel": "email", "target": "not-an-email"})


if __name__ == "__main__":
    unittest.main()
