# StubbleTrace — Delhi NCR Smog Source Attribution (Built on AWS)

> **WeMakeDevs Winter Hacks 2026 (AWS Builder Center — Bharat Builds Tour #03)**

StubbleTrace answers the question every resident of Delhi NCR asks every winter morning:
**"Why did AQI spike today — and where is it actually coming from?"**

Instead of just showing a red AQI number, StubbleTrace combines **live atmospheric & pollutant data**, **upwind fire-corridor wind alignment**, and **temperature-inversion (boundary layer height) analysis** inside a serverless AWS pipeline — complete with an interactive **What-If Policy & Wind Simulator** and a daily plain-English **Amazon Bedrock** smog briefing.

---

## Live Data Sources (What Builds the Basis)

| Source | Status | Data Provided |
|---|---|---|
| **Open-Meteo Air Quality & Weather API** | **Live (no API key)** | Real-time `PM2.5`, `PM10`, `NO₂`, `SO₂`, `CO`, `O₃`, `dust`, `AOD`, `wind speed/direction`, and `boundary layer height` across 8 Delhi NCR zones |
| **NASA FIRMS (`VIIRS_SNPP_NRT`)** | Live with `NASA_FIRMS_MAP_KEY` (labeled reference clusters otherwise) | Active agricultural fire hotspots across Punjab, Haryana & Western UP |
| **OpenAQ / CPCB Ground Stations** | Configurable in AWS (`OPENAQ_API_KEY`) | Official regulatory station validation across Delhi, Noida, Ghaziabad & Gurugram |

> **Transparency note:** Source percentages are a physics-informed attribution estimate (combining wind bearing alignment with NW fire corridors, shallow boundary layer inversion trapping, `NO₂`/`CO` combustion proxies, `SO₂` industrial proxy, and `PM10–PM2.5`/dust ratios) — not a full WRF-Chem satellite dispersion model.

---

## AWS Serverless Architecture

```mermaid
flowchart LR
  EB["Amazon EventBridge (Hourly)"] --> LI["AWS Lambda: ingest_handler.py"]
  OM["Open-Meteo Live AQ & Weather"] --> LI
  NF["NASA FIRMS (VIIRS Fires)"] --> LI
  LI --> S3["Amazon S3 (Partitioned JSON)"]
  LI --> DDB["Amazon DynamoDB (Latest Snapshot)"]
  LI --> SNS["Amazon SNS (AQI Spike Alerts)"]
  S3 --> ATH["Amazon Athena (Historical SQL)"]
  UI["StubbleTrace Dashboard (S3 / CloudFront)"] --> APIGW["Amazon API Gateway (HTTP API)"]
  APIGW --> LA["AWS Lambda: attribution_handler.py"]
  LA --> BR["Amazon Bedrock (Nova Micro Briefing)"]
```

- **IaC:** [aws/template.yaml](aws/template.yaml) (AWS SAM / CloudFormation)
- **Athena schema:** [aws/athena_schema.sql](aws/athena_schema.sql)
- **Lambda handlers:** [aws/lambda/ingest_handler.py](aws/lambda/ingest_handler.py) and [aws/lambda/attribution_handler.py](aws/lambda/attribution_handler.py)

---

## Key Features

- **Real-time NCR AQI & GRAP stage detection** using the official CPCB India PM2.5 sub-index formula across 8 stations (Anand Vihar, ITO, Connaught Place, Dwarka, Rohini, Gurugram, Noida, Ghaziabad).
- **Wind-Plume & Fire Corridor Map (Leaflet):** Highlights upwind Punjab/Haryana/W-UP fire clusters aligned within ±45° of the live wind vector.
- **Estimated Source Attribution (Chart.js):** Breaks down Crop Residue Plumes, Vehicles/Traffic, Construction/Road Dust, Inversion Trapping, and Industry/Kilns.
- **Interactive What-If Simulator:** Shift wind direction/speed or cut stubble burning, construction dust, and traffic (0–100%) to watch AQI and source shares recompute live.
- **24-Hour PM2.5 vs Boundary Layer Chart:** Visually proves how nighttime temperature inversions trap smog at street level.
- **Amazon Bedrock Daily Briefing:** Generates a concise plain-English summary (with deterministic fallback for zero-key local demos).

---

## Quickstart (Run Locally in 1 Command)

Zero external dependencies required — uses Python standard library:

```bash
python3 backend/server.py
```

Open **http://localhost:8080** in your browser.

### Optional Environment Variables
```bash
export NASA_FIRMS_MAP_KEY="your_free_firms_key"
export OPENAQ_API_KEY="your_openaq_key"
export ENABLE_BEDROCK="true"
export AWS_REGION="ap-south-1"
```

## Deploy to AWS (SAM)

```bash
cd aws
sam build
sam deploy --guided
```
