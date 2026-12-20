"""StubbleTrace — AWS Lambda: Smog Source Attribution & Bedrock AI Briefing.

Computes a physics-informed source breakdown for Delhi NCR from live:
  - Wind direction & speed (transport from NW crop-burning corridor vs stagnation)
  - Boundary layer height (winter temperature inversion trapping)
  - NO2 & CO levels (vehicular & industrial combustion proxy)
  - Dust & PM10/PM2.5 ratio (construction & road dust proxy)
  - SO2 levels (industrial / thermal power / brick kiln proxy)

Supports interactive What-If simulation overrides via query params or POST body:
  - wind_dir_deg: override wind direction (0-360)
  - wind_speed_kmh: override wind speed
  - stubble_pct_cut: reduce regional stubble burning (0-100%)
  - construction_pct_cut: reduce construction/dust (0-100%)
  - traffic_pct_cut: reduce vehicular emissions (0-100%)
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Dict, List

from ingest_handler import aqi_category, collect_snapshot, pm25_to_india_aqi


def compass_label(deg: float) -> str:
    dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return dirs[int(((deg % 360) + 11.25) // 22.5) % 16]


def compute_attribution(snapshot: Dict[str, Any], overrides: Dict[str, Any] | None = None) -> Dict[str, Any]:
    ov = overrides or {}
    all_stations = snapshot.get("stations", [])
    station_id = str(ov.get("station_id") or "all").strip()
    if station_id and station_id != "all":
        matched = [s for s in all_stations if s.get("id") == station_id]
        stations = matched if matched else all_stations
    else:
        stations = all_stations
    n = max(1, len(stations))

    hour_idx_raw = ov.get("hour_index")
    use_hour_idx = None
    if hour_idx_raw is not None:
        try:
            hi = int(hour_idx_raw)
            sample_len = len(stations[0].get("hourly_pm25", [])) if stations else 0
            if sample_len > 0:
                use_hour_idx = max(0, min(sample_len - 1, hi))
        except (TypeError, ValueError):
            use_hour_idx = None

    if use_hour_idx is not None:
        avg_pm25 = sum(float(s["hourly_pm25"][use_hour_idx]) for s in stations if len(s.get("hourly_pm25", [])) > use_hour_idx) / n
        avg_wind_speed_base = sum(float(s["hourly_wind_speed"][use_hour_idx]) for s in stations if len(s.get("hourly_wind_speed", [])) > use_hour_idx) / n
        avg_wind_dir_base = sum(float(s["hourly_wind_dir"][use_hour_idx]) for s in stations if len(s.get("hourly_wind_dir", [])) > use_hour_idx) / n
        avg_blh = sum(float(s["hourly_blh"][use_hour_idx]) for s in stations if len(s.get("hourly_blh", [])) > use_hour_idx) / n
        selected_timestamp = stations[0]["hourly_times"][use_hour_idx] if len(stations[0].get("hourly_times", [])) > use_hour_idx else "Current"
    else:
        avg_pm25 = sum(s["pm25"] for s in stations) / n
        avg_wind_speed_base = sum(s["wind_speed_kmh"] for s in stations) / n
        avg_wind_dir_base = sum(s["wind_dir_deg"] for s in stations) / n
        avg_blh = sum(s["boundary_layer_m"] for s in stations) / n
        selected_timestamp = "Live"

    avg_pm10 = sum(s["pm10"] for s in stations) / n
    avg_no2 = sum(s["no2"] for s in stations) / n
    avg_so2 = sum(s["so2"] for s in stations) / n
    avg_co = sum(s["co"] for s in stations) / n
    avg_dust = sum(s["dust"] for s in stations) / n
    avg_wind_speed = float(ov.get("wind_speed_kmh", avg_wind_speed_base))
    avg_wind_dir = float(ov.get("wind_dir_deg", avg_wind_dir_base)) % 360

    # What-If policy sliders (0 to 100% reduction)
    stubble_cut = max(0.0, min(100.0, float(ov.get("stubble_pct_cut", 0))))
    construction_cut = max(0.0, min(100.0, float(ov.get("construction_pct_cut", 0))))
    traffic_cut = max(0.0, min(100.0, float(ov.get("traffic_pct_cut", 0))))

    # 1. Upwind Stubble / Biomass Plume Alignment (NW corridor ~300-340 deg)
    aligned_hotspots = 0
    total_hotspots = 0
    for c in snapshot.get("fires", {}).get("clusters", []):
        total_hotspots += int(c.get("hotspots", 0))
        bearing = float(c.get("bearing_from_delhi", 320.0))
        diff = abs(((avg_wind_dir - bearing) + 180) % 360 - 180)
        if diff <= 45:
            aligned_hotspots += int(c.get("hotspots", 0))

    nw_diff = abs(((avg_wind_dir - 320.0) + 180) % 360 - 180)
    nw_alignment = max(0.0, math.cos(math.radians(min(90.0, nw_diff))))
    wind_transport = min(1.3, max(0.25, avg_wind_speed / 10.0))
    stubble_score = (18.0 + 38.0 * nw_alignment) * (0.6 + 0.4 * wind_transport)
    if total_hotspots > 0:
        stubble_score *= (0.7 + 0.6 * (aligned_hotspots / total_hotspots))
    stubble_score *= (1.0 - stubble_cut / 100.0)

    # 2. Traffic & Vehicular Combustion (NO2 + CO proxy)
    traffic_raw = 22.0 + min(26.0, avg_no2 * 0.35) + min(14.0, avg_co / 180.0)
    traffic_score = traffic_raw * (1.0 - traffic_cut / 100.0)

    # 3. Construction & Road Dust (dust ug/m3 + coarse PM10-PM2.5 gap)
    coarse_gap = max(0.0, avg_pm10 - avg_pm25)
    dust_score = (14.0 + min(24.0, avg_dust * 0.25) + min(16.0, coarse_gap * 0.14)) * (1.0 - construction_cut / 100.0)

    # 4. Industrial / Brick Kilns / Power (SO2 proxy)
    industrial_score = 10.0 + min(20.0, avg_so2 * 0.65)

    # 5. Inversion & Stagnation Trapping (low wind + shallow boundary layer)
    inversion_factor = 1.0
    if avg_blh < 350:
        inversion_factor += 0.35
    elif avg_blh < 550:
        inversion_factor += 0.15
    if avg_wind_speed < 6.0:
        inversion_factor += 0.30
    elif avg_wind_speed < 10.0:
        inversion_factor += 0.12

    stagnation_score = max(4.0, (inversion_factor - 1.0) * 48.0)

    # Normalize to percentages summing to 100
    raw_items = [
        ("Crop Residue & Biomass Plumes", stubble_score, "#ef4444", "Upwind NW fires (Punjab / Haryana / W-UP) carried by wind"),
        ("Vehicles & Traffic Combustion", traffic_score, "#f97316", "NO2 & CO spike along ITO, Anand Vihar & highway corridors"),
        ("Construction & Road Dust", dust_score, "#eab308", "Coarse PM10-PM2.5 dust from urban corridors & dry roads"),
        ("Stagnation & Inversion Trap", stagnation_score, "#8b5cf6", f"Shallow {int(avg_blh)}m boundary layer trapping local smoke"),
        ("Industry, Kilns & Energy", industrial_score, "#3b82f6", "SO2 signature from East Delhi / Ghaziabad industrial belt"),
    ]
    total_raw = sum(v for _, v, _, _ in raw_items) or 1.0
    sources: List[Dict[str, Any]] = []
    for name, val, color, detail in raw_items:
        pct = round((val / total_raw) * 100, 1)
        sources.append({
            "name": name,
            "percent": pct,
            "color": color,
            "detail": detail,
        })
    sources.sort(key=lambda x: x["percent"], reverse=True)

    # Simulated PM2.5 / AQI when overrides are applied
    baseline_total_no_cut = (
        (stubble_score / max(0.01, 1.0 - stubble_cut / 100.0))
        + (traffic_score / max(0.01, 1.0 - traffic_cut / 100.0))
        + (dust_score / max(0.01, 1.0 - construction_cut / 100.0))
        + industrial_score
        + stagnation_score
    )
    ratio = total_raw / max(0.01, baseline_total_no_cut)
    simulated_pm25 = round(max(18.0, avg_pm25 * ratio), 1)
    simulated_aqi = pm25_to_india_aqi(simulated_pm25)
    baseline_aqi = pm25_to_india_aqi(avg_pm25)
    cat = aqi_category(simulated_aqi)

    # Determine dominant spike driver & "why today" explanation
    top_source = sources[0]
    wind_compass = compass_label(avg_wind_dir)

    spike_reasons = []
    if nw_alignment > 0.5:
        spike_reasons.append(f"Winds from {wind_compass} ({int(avg_wind_dir)}°) align directly with the Punjab–Haryana fire corridor ({aligned_hotspots} upwind hotspots).")
    else:
        spike_reasons.append(f"Winds from {wind_compass} ({int(avg_wind_dir)}°) reduce direct NW stubble inflow, making local sources dominant.")
    if avg_wind_speed < 8:
        spike_reasons.append(f"Low wind speed ({avg_wind_speed:.1f} km/h) prevents dispersion across the NCR basin.")
    if avg_blh < 450:
        spike_reasons.append(f"Shallow boundary layer ({int(avg_blh)} m) indicates winter temperature inversion trapping pollutants near street level.")
    if avg_no2 > 45:
        spike_reasons.append(f"Elevated NO2 ({avg_no2:.1f} µg/m³) points to heavy vehicular combustion buildup.")

    ai_briefing = generate_bedrock_briefing({
        "baseline_aqi": baseline_aqi,
        "simulated_aqi": simulated_aqi,
        "top_source": top_source["name"],
        "top_percent": top_source["percent"],
        "wind_compass": wind_compass,
        "wind_speed_kmh": round(avg_wind_speed, 1),
        "boundary_layer_m": int(avg_blh),
        "grap_stage": cat["grap"],
        "reasons": spike_reasons,
    })

    return {
        "ncr_summary": {
            "station_id": station_id,
            "station_name": stations[0]["name"] if len(stations) == 1 else "Delhi NCR Average (8 Stations)",
            "selected_timestamp": selected_timestamp,
            "baseline_pm25": round(avg_pm25, 1),
            "baseline_aqi": baseline_aqi,
            "simulated_pm25": simulated_pm25,
            "simulated_aqi": simulated_aqi,
            "delta_aqi": simulated_aqi - baseline_aqi,
            "category": cat["label"],
            "color": cat["color"],
            "grap_stage": cat["grap"],
            "avg_pm10": round(avg_pm10, 1),
            "avg_no2": round(avg_no2, 1),
            "avg_so2": round(avg_so2, 1),
            "avg_co": round(avg_co, 1),
            "avg_dust": round(avg_dust, 1),
            "wind_speed_kmh": round(avg_wind_speed, 1),
            "wind_dir_deg": round(avg_wind_dir, 1),
            "wind_compass": wind_compass,
            "boundary_layer_m": round(avg_blh, 0),
            "aligned_hotspots": aligned_hotspots,
            "total_hotspots": total_hotspots,
        },
        "sources": sources,
        "why_today": spike_reasons,
        "ai_briefing": ai_briefing,
        "overrides_applied": {
            "wind_dir_deg": round(avg_wind_dir, 1),
            "wind_speed_kmh": round(avg_wind_speed, 1),
            "stubble_pct_cut": stubble_cut,
            "construction_pct_cut": construction_cut,
            "traffic_pct_cut": traffic_cut,
        },
    }


def generate_bedrock_briefing(ctx: Dict[str, Any]) -> Dict[str, str]:
    """Use Amazon Bedrock (when configured in AWS) to produce a plain-English daily smog briefing."""
    model_id = os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-micro-v1:0")
    use_bedrock = os.environ.get("ENABLE_BEDROCK", "false").lower() == "true"

    if use_bedrock:
        try:
            import boto3  # type: ignore

            client = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "ap-south-1"))
            prompt = (
                f"You are StubbleTrace, an atmospheric analyst for Delhi NCR. "
                f"In 3 concise bullet points (no markdown headers), explain why AQI is {ctx['simulated_aqi']} "
                f"({ctx['grap_stage']}), dominated by {ctx['top_source']} ({ctx['top_percent']}%), "
                f"wind {ctx['wind_compass']} at {ctx['wind_speed_kmh']} km/h, boundary layer {ctx['boundary_layer_m']}m. "
                f"Include 1 citizen action."
            )
            resp = client.converse(
                modelId=model_id,
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": 180, "temperature": 0.3},
            )
            text = resp["output"]["message"]["content"][0]["text"]
            return {"engine": f"Amazon Bedrock ({model_id})", "text": text}
        except Exception:
            pass

    direction_note = (
        f"transporting upwind agricultural plumes into Delhi NCR"
        if ctx["wind_compass"] in ("NW", "NNW", "WNW", "N", "W")
        else f"shifting inflow away from the primary NW fire corridor"
    )
    text = (
        f"Delhi NCR is currently at AQI {ctx['simulated_aqi']} ({ctx['grap_stage']}), driven primarily by "
        f"{ctx['top_source']} ({ctx['top_percent']}%). Surface winds are blowing from the {ctx['wind_compass']} "
        f"at {ctx['wind_speed_kmh']} km/h, {direction_note}, while a {ctx['boundary_layer_m']} m boundary layer "
        f"keeps fine PM2.5 particles concentrated near ground level. "
        f"Recommended action: avoid outdoor cardio during peak inversion hours (6–10 AM & 7–11 PM), "
        f"keep windows sealed during {ctx['wind_compass']} gusts, and run HEPA filtration indoors."
    )
    return {"engine": "Deterministic Fallback (enable ENABLE_BEDROCK=true on AWS)", "text": text}


def lambda_handler(event: Dict[str, Any], context: Any = None) -> Dict[str, Any]:
    """AWS API Gateway -> Lambda handler for GET/POST /api/attribution."""
    params = event.get("queryStringParameters") or {}
    body = event.get("body")
    if body:
        try:
            parsed = json.loads(body) if isinstance(body, str) else body
            params = {**params, **parsed}
        except Exception:
            pass

    snapshot = collect_snapshot()
    overrides = {
        k: float(params[k])
        for k in ("wind_dir_deg", "wind_speed_kmh", "stubble_pct_cut", "construction_pct_cut", "traffic_pct_cut")
        if k in params and params[k] not in (None, "")
    }
    attribution = compute_attribution(snapshot, overrides)

    payload = {
        **snapshot,
        "attribution": attribution,
    }
    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
        "body": json.dumps(payload),
    }
