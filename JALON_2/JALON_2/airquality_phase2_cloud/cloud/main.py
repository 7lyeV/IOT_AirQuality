"""AirQuality Cloud API and lightweight live dashboard.

Development deployment: FastAPI + SQLite running on the team's computer.
For the project demo this represents the Cloud application layer; move the
service/database to a remote VM or cloud host for a distributed deployment.
"""

from __future__ import annotations

import hmac
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("CLOUD_DB_PATH", str(BASE_DIR / "cloud.db")))
# Demo-only fallback. Set CLOUD_API_KEY in the environment before any shared deployment.
CLOUD_API_KEY = os.getenv("CLOUD_API_KEY", "dev-airquality-team02-change-me")


class MeasurementIn(BaseModel):
    """Payload contract shared by the Edge firmware, Fog and Cloud."""

    model_config = ConfigDict(extra="allow")

    schema_version: str = "1.0"
    team_id: str = Field(min_length=1, max_length=64)
    room_id: str = Field(min_length=1, max_length=64)
    device_id: str = Field(min_length=1, max_length=64)
    uptime_ms: int = Field(ge=0)
    temperature_c: float | None = None
    humidity_pct: float | None = Field(default=None, ge=0, le=100)
    light_raw: int | None = Field(default=None, ge=0)
    co2_sim_raw: int | None = Field(default=None, ge=0)
    co2_sim_ppm: float | None = Field(default=None, ge=0)
    co2_source: str | None = None
    air_quality_class: str | None = None
    classifier: str | None = None
    data_labels: dict[str, str] = Field(default_factory=dict)
    fog_received_at_utc: str | None = None
    fog_row_id: int = Field(ge=1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    yield


app = FastAPI(
    title="AirQuality Cloud API",
    description="Cloud ingestion and monitoring API for the AirQuality AIoT prototype.",
    version="1.0.0",
    lifespan=lifespan,
)


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database() -> None:
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS measurements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at_cloud_utc TEXT NOT NULL,
                fog_received_at_utc TEXT,
                fog_row_id INTEGER,
                schema_version TEXT,
                team_id TEXT NOT NULL,
                room_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                uptime_ms INTEGER NOT NULL,
                temperature_c REAL,
                humidity_pct REAL,
                light_raw INTEGER,
                co2_sim_raw INTEGER,
                co2_sim_ppm REAL,
                co2_source TEXT,
                air_quality_class TEXT,
                classifier TEXT,
                data_labels_json TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                UNIQUE(team_id, device_id, fog_row_id)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_measurements_received ON measurements(received_at_cloud_utc)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_measurements_team_room ON measurements(team_id, room_id)"
        )
        connection.commit()


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    if not x_api_key or not hmac.compare_digest(x_api_key, CLOUD_API_KEY):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-API-Key",
        )


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    import json

    item["data_labels"] = json.loads(item.pop("data_labels_json"))
    item.pop("raw_json", None)
    return item


@app.get("/health")
def health() -> dict[str, str]:
    with get_connection() as connection:
        connection.execute("SELECT 1").fetchone()
    return {"status": "ok", "service": "airquality-cloud", "database": "connected"}


@app.post("/api/v1/measurements", status_code=status.HTTP_201_CREATED)
def ingest_measurement(
    measurement: MeasurementIn,
    _: None = Depends(require_api_key),
) -> dict[str, Any]:
    """Accept one Fog measurement; duplicate retransmissions are idempotent."""
    import json

    data = measurement.model_dump()
    received_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    raw_json = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    labels_json = json.dumps(data.get("data_labels", {}), ensure_ascii=False)

    with get_connection() as connection:
        try:
            cursor = connection.execute(
                """
                INSERT INTO measurements (
                    received_at_cloud_utc, fog_received_at_utc, fog_row_id,
                    schema_version, team_id, room_id, device_id, uptime_ms,
                    temperature_c, humidity_pct, light_raw, co2_sim_raw,
                    co2_sim_ppm, co2_source, air_quality_class, classifier,
                    data_labels_json, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    received_at,
                    data.get("fog_received_at_utc"),
                    data.get("fog_row_id"),
                    data.get("schema_version"),
                    data["team_id"],
                    data["room_id"],
                    data["device_id"],
                    data["uptime_ms"],
                    data.get("temperature_c"),
                    data.get("humidity_pct"),
                    data.get("light_raw"),
                    data.get("co2_sim_raw"),
                    data.get("co2_sim_ppm"),
                    data.get("co2_source"),
                    data.get("air_quality_class"),
                    data.get("classifier"),
                    labels_json,
                    raw_json,
                ),
            )
            connection.commit()
            return {
                "status": "created",
                "measurement_id": int(cursor.lastrowid),
                "received_at_cloud_utc": received_at,
            }
        except sqlite3.IntegrityError:
            existing = connection.execute(
                """SELECT id FROM measurements
                   WHERE team_id = ? AND device_id = ? AND fog_row_id = ?""",
                (data["team_id"], data["device_id"], data["fog_row_id"]),
            ).fetchone()
            if existing is None:
                raise
            return {"status": "duplicate", "measurement_id": int(existing["id"])}


@app.get("/api/v1/summary")
def summary() -> dict[str, Any]:
    with get_connection() as connection:
        total = connection.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
        latest = connection.execute(
            """SELECT id, received_at_cloud_utc, team_id, room_id, device_id,
                      temperature_c, humidity_pct, co2_sim_ppm, air_quality_class
               FROM measurements ORDER BY id DESC LIMIT 1"""
        ).fetchone()
    return {"total_measurements": total, "latest": dict(latest) if latest else None}


@app.get("/api/v1/measurements")
def list_measurements(
    limit: int = Query(default=50, ge=1, le=500),
    team_id: str | None = None,
    room_id: str | None = None,
) -> dict[str, Any]:
    conditions: list[str] = []
    params: list[Any] = []
    if team_id:
        conditions.append("team_id = ?")
        params.append(team_id)
    if room_id:
        conditions.append("room_id = ?")
        params.append(room_id)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with get_connection() as connection:
        total = connection.execute(
            f"SELECT COUNT(*) FROM measurements {where}", params
        ).fetchone()[0]
        rows = connection.execute(
            f"SELECT * FROM measurements {where} ORDER BY id DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
    return {"total": total, "items": [row_to_dict(row) for row in rows]}


DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
  <title>AirQuality | Cloud dashboard</title>
  <style>
    :root { color-scheme: light; font-family: Inter, Segoe UI, Arial, sans-serif; }
    body { margin: 0; background: #f4f7fb; color: #172033; }
    header { background: #12213a; color: white; padding: 22px max(20px, calc((100% - 1100px)/2)); }
    header h1 { margin: 0 0 5px; font-size: 24px; } header p { margin: 0; color: #c8d3e5; }
    main { max-width: 1100px; margin: 24px auto; padding: 0 18px; }
    .cards { display: grid; grid-template-columns: repeat(auto-fit,minmax(190px,1fr)); gap: 14px; }
    .card, .panel { background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 17px; box-shadow: 0 2px 8px #1020400a; }
    .muted { color: #64748b; font-size: 13px; } .metric { font-size: 28px; font-weight: 700; margin-top: 8px; }
    .panel { margin-top: 18px; overflow: hidden; } .panel h2 { font-size: 17px; margin: 0 0 12px; }
    .scroll { overflow-x: auto; } table { width: 100%; border-collapse: collapse; font-size: 13px; white-space: nowrap; }
    th, td { text-align: left; padding: 10px 9px; border-bottom: 1px solid #edf1f6; }
    th { color: #64748b; font-weight: 600; background: #fafbfd; }
    .status { display: inline-block; border-radius: 999px; padding: 4px 9px; background: #e8f7ef; color: #167344; font-size: 12px; }
    .foot { color: #718096; font-size: 12px; margin: 15px 2px; }
  </style>
</head>
<body>
<header><h1>AirQuality</h1><p>Cloud monitoring · classroom indoor-air simulation</p></header>
<main>
  <section class="cards">
    <div class="card"><div class="muted">Cloud measurements stored</div><div class="metric" id="total">—</div></div>
    <div class="card"><div class="muted">Latest temperature</div><div class="metric" id="temp">—</div></div>
    <div class="card"><div class="muted">Latest humidity</div><div class="metric" id="humidity">—</div></div>
    <div class="card"><div class="muted">Latest air-quality class</div><div class="metric" id="quality">—</div></div>
  </section>
  <section class="panel"><h2>Latest measurements</h2>
    <div class="scroll"><table><thead><tr><th>Cloud received (UTC)</th><th>Room</th><th>Device</th><th>Temp (°C)</th><th>Humidity (%)</th><th>CO₂ simulated (ppm)</th><th>Class</th></tr></thead>
    <tbody id="rows"><tr><td colspan="7">Waiting for data…</td></tr></tbody></table></div>
  </section>
  <p class="foot">Refreshes every 5 seconds · CO₂ is simulated from a potentiometer, not physically measured.</p>
</main>
<script>
async function refresh() {
  try {
    const [summary, measurements] = await Promise.all([
      fetch('/api/v1/summary').then(r => r.json()),
      fetch('/api/v1/measurements?limit=20').then(r => r.json())
    ]);
    document.getElementById('total').textContent = summary.total_measurements;
    const latest = summary.latest;
    document.getElementById('temp').textContent = latest?.temperature_c == null ? '—' : Number(latest.temperature_c).toFixed(1) + ' °C';
    document.getElementById('humidity').textContent = latest?.humidity_pct == null ? '—' : Number(latest.humidity_pct).toFixed(1) + ' %';
    document.getElementById('quality').textContent = latest?.air_quality_class ?? '—';
    const tbody = document.getElementById('rows'); tbody.replaceChildren();
    if (!measurements.items.length) {
      const tr = document.createElement('tr'); const td = document.createElement('td'); td.colSpan = 7; td.textContent = 'No measurements received yet.'; tr.append(td); tbody.append(tr); return;
    }
    for (const item of measurements.items) {
      const tr = document.createElement('tr');
      const values = [item.received_at_cloud_utc, item.room_id, item.device_id,
        item.temperature_c == null ? '—' : Number(item.temperature_c).toFixed(1),
        item.humidity_pct == null ? '—' : Number(item.humidity_pct).toFixed(1),
        item.co2_sim_ppm == null ? '—' : Number(item.co2_sim_ppm).toFixed(1),
        item.air_quality_class ?? '—'];
      for (const value of values) { const td = document.createElement('td'); td.textContent = value; tr.append(td); }
      tbody.append(tr);
    }
  } catch (error) { console.error('Dashboard refresh failed:', error); }
}
refresh(); setInterval(refresh, 5000);
</script>
</body></html>"""


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return DASHBOARD_HTML


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
