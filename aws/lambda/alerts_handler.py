"""StubbleTrace — AWS Lambda: Alerts Subscription & GRAP Stage Action Engine.

Handles:
  - GET  /api/grap-playbook?aqi=331   -> Actionable GRAP enforcement & citizen guidance
  - POST /api/alerts/subscribe        -> Registers email/phone/webhook for AQI spike alerts
                                         (writes to DynamoDB + Amazon SNS when deployed)
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

LOCAL_STORE_PATH = Path(__file__).resolve().parent.parent.parent / "backend" / "alerts_store.json"

GRAP_STAGES: List[Dict[str, Any]] = [
    {
        "stage": "None",
        "min_aqi": 0,
        "max_aqi": 200,
        "color": "#22c55e",
        "authority_actions": [
            "Maintain routine road sweeping and water sprinkling.",
            "Continue continuous ambient air quality monitoring across CPCB stations.",
        ],
        "citizen_actions": [
            "Normal outdoor activity safe for most residents.",
            "Sensitive groups should monitor hourly PM2.5 during early mornings.",
        ],
    },
    {
        "stage": "GRAP Stage I",
        "min_aqi": 201,
        "max_aqi": 300,
        "color": "#f97316",
        "authority_actions": [
            "Enforce dust mitigation rules at construction sites > 500 sq. m.",
            "Strict ban on open garbage and biomass burning in all wards.",
            "Mechanized road sweeping and periodic water sprinkling on traffic corridors.",
        ],
        "citizen_actions": [
            "Avoid prolonged outdoor exertion near arterial roads.",
            "Keep car windows closed with AC recirculation on during rush hour.",
        ],
    },
    {
        "stage": "GRAP Stage II",
        "min_aqi": 301,
        "max_aqi": 400,
        "color": "#ef4444",
        "authority_actions": [
            "Stop use of diesel generator sets except emergency services.",
            "Increase parking fees to discourage private vehicle trips; boost metro/bus frequency.",
            "Daily anti-smog gun deployment at identified PM2.5 hotspots.",
        ],
        "citizen_actions": [
            "Shift outdoor workouts indoors, especially between 6–10 AM & 7–11 PM.",
            "Use N95/FFP2 masks during commutes; run HEPA purifier indoors.",
        ],
    },
    {
        "stage": "GRAP Stage III",
        "min_aqi": 401,
        "max_aqi": 450,
        "color": "#b91c1c",
        "authority_actions": [
            "Halt non-essential construction and demolition across Delhi NCR.",
            "Restrict BS-III petrol and BS-IV diesel four-wheelers.",
            "Consider hybrid classes for primary schools (up to Grade V).",
        ],
        "citizen_actions": [
            "Minimize all non-essential outdoor exposure; seal window gaps.",
            "Children, elderly, and asthma patients should stay indoors with filtration.",
        ],
    },
    {
        "stage": "GRAP Stage IV",
        "min_aqi": 451,
        "max_aqi": 999,
        "color": "#7f1d1d",
        "authority_actions": [
            "Stop entry of non-essential trucks into Delhi; ban non-essential diesel HCVs.",
            "Move schools to online mode and enable 50% work-from-home advisories.",
            "Halt highway/linear public construction projects until AQI drops below 400.",
        ],
        "citizen_actions": [
            "Emergency air quality: avoid going outdoors completely if possible.",
            "Mandatory N95 mask for any essential trip; check indoor PM2.5 continuously.",
        ],
    },
]


def get_grap_playbook(aqi: int) -> Dict[str, Any]:
    for entry in GRAP_STAGES:
        if entry["min_aqi"] <= aqi <= entry["max_aqi"]:
            return {**entry, "aqi": aqi}
    return {**GRAP_STAGES[-1], "aqi": aqi}


def _validate_contact(channel: str, target: str) -> bool:
    t = target.strip()
    if channel == "email":
        return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", t))
    if channel == "sms":
        return bool(re.match(r"^\+?[1-9]\d{7,14}$", t))
    return False


def save_subscription(payload: Dict[str, Any]) -> Dict[str, Any]:
    channel = str(payload.get("channel", "email")).lower()
    target = str(payload.get("target", "")).strip()
    station_id = str(payload.get("station_id", "ncr-avg")).strip()
    threshold_aqi = int(payload.get("threshold_aqi", 300))

    if channel not in ("email", "sms"):
        raise ValueError("channel must be 'email' or 'sms'")
    if not _validate_contact(channel, target):
        raise ValueError(f"Invalid {channel} format: {target}")
    threshold_aqi = max(50, min(500, threshold_aqi))

    record = {
        "id": str(uuid.uuid4()),
        "channel": channel,
        "target": target,
        "station_id": station_id,
        "threshold_aqi": threshold_aqi,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "active",
    }

    table_name = os.environ.get("SNAPSHOT_TABLE")
    topic_arn = os.environ.get("ALERT_TOPIC_ARN")
    persisted_to = "local-store"

    if table_name:
        try:
            import boto3  # type: ignore

            ddb = boto3.resource("dynamodb")
            table = ddb.Table(table_name)
            table.put_item(
                Item={
                    "pk": f"ALERT#{station_id}",
                    "sk": f"{record['created_at']}#{record['id']}",
                    **record,
                }
            )
            persisted_to = "dynamodb"
            if topic_arn and channel in ("email", "sms"):
                sns = boto3.client("sns")
                sns.subscribe(TopicArn=topic_arn, Protocol=channel, Endpoint=target)
                persisted_to = "dynamodb+sns"
        except Exception as exc:
            record["aws_warning"] = str(exc)

    if persisted_to == "local-store":
        LOCAL_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        existing: List[Dict[str, Any]] = []
        if LOCAL_STORE_PATH.exists():
            try:
                existing = json.loads(LOCAL_STORE_PATH.read_text(encoding="utf-8"))
            except Exception:
                existing = []
        existing.append(record)
        LOCAL_STORE_PATH.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    return {"ok": True, "subscription": record, "persisted_to": persisted_to}


def lambda_handler(event: Dict[str, Any], context: Any = None) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}
    method = (event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod") or "GET").upper()

    if method == "GET":
        params = event.get("queryStringParameters") or {}
        aqi = int(params.get("aqi", 300))
        return {"statusCode": 200, "headers": headers, "body": json.dumps(get_grap_playbook(aqi))}

    try:
        raw_body = event.get("body") or "{}"
        payload = json.loads(raw_body) if isinstance(raw_body, str) else raw_body
        result = save_subscription(payload)
        return {"statusCode": 201, "headers": headers, "body": json.dumps(result)}
    except ValueError as exc:
        return {"statusCode": 400, "headers": headers, "body": json.dumps({"ok": False, "error": str(exc)})}
