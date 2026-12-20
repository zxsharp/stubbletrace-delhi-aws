-- Amazon Athena external table for StubbleTrace S3 raw snapshots
-- Partitioned by date and hour: s3://<bucket>/raw/date=YYYY-MM-DD/hour=HH/snapshot.json

CREATE DATABASE IF NOT EXISTS stubbletrace;

CREATE EXTERNAL TABLE IF NOT EXISTS stubbletrace.raw_snapshots (
  source string,
  source_mode string,
  fetched_at string,
  stations array<struct<
    id: string,
    name: string,
    zone: string,
    lat: double,
    lon: double,
    pm25: double,
    pm10: double,
    no2: double,
    so2: double,
    co: double,
    o3: double,
    dust: double,
    wind_speed_kmh: double,
    wind_dir_deg: double,
    boundary_layer_m: double,
    aqi: int,
    category: string,
    grap_stage: string
  >>,
  fires struct<
    source: string,
    source_mode: string,
    total_hotspots: int
  >
)
PARTITIONED BY (
  `date` string,
  `hour` string
)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
LOCATION 's3://REPLACE_WITH_RAW_DATA_BUCKET/raw/';

-- Discover partitions:
-- MSCK REPAIR TABLE stubbletrace.raw_snapshots;
