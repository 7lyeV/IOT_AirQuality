# AirQuality – Phase 2 Cloud implementation

This package extends the currently working Edge → Fog prototype with a Cloud REST API, a small live dashboard, Cloud-side SQLite storage, and automatic Fog-to-Cloud forwarding.

## Data path

```text
Wokwi ESP32 (Edge)
    | MQTT: m2i2a/equipe02/edge/mesures
    v
Fog: fog_receiver.py
    | 1. save measurement locally first (Fog SQLite)
    | 2. POST JSON over HTTP REST
    v
Cloud: FastAPI (port 8000)
    | validate payload + API key
    | save centrally + deduplicate retries
    v
Cloud SQLite + live dashboard
```

The Fog service keeps every MQTT measurement in its local database. If Cloud is offline, the row stays in Fog with `cloud_synced = 0`; the background worker retries it automatically. Cloud uses `fog_row_id` as an idempotency key per team/device so retrying a POST does not create a second Cloud row.

## 1. Start the Cloud service (PowerShell window 1)

From the extracted project directory:

```powershell
cd cloud
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
$env:CLOUD_API_KEY = "dev-airquality-team02-change-me"
py -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Keep this terminal open. Open these URLs in your browser:

- Dashboard: http://127.0.0.1:8000/
- Health check: http://127.0.0.1:8000/health
- Interactive API docs: http://127.0.0.1:8000/docs
- Measurement list: http://127.0.0.1:8000/api/v1/measurements

The Cloud database is created automatically at `cloud/cloud.db`.

## 2. Start the Fog service (PowerShell window 2)

From the extracted project directory, open a second PowerShell window:

```powershell
cd fog
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
$env:CLOUD_API_KEY = "dev-airquality-team02-change-me"
$env:CLOUD_API_URL = "http://127.0.0.1:8000/api/v1/measurements"
py fog_receiver.py
```

If you already have the Fog virtual environment from the earlier stage, you can reuse it; just install `fog/requirements.txt` if necessary and set the two environment variables before running `fog_receiver.py`.

## 3. Start or keep the Edge simulation running

Run the existing Wokwi ESP32 simulation. The Fog terminal should show MQTT measurements being stored, followed by logs like:

```text
Cloud sync OK | Fog row=1 | Cloud measurement=1 | status=created
Cloud sync OK | Fog row=2 | Cloud measurement=2 | status=created
```

The dashboard at http://127.0.0.1:8000/ should refresh every five seconds and show the total number of Cloud records and the latest readings.

## 4. Verify Cloud storage

Open a third PowerShell window in the `cloud` folder and run:

```powershell
py -c "import sqlite3; c=sqlite3.connect('cloud.db'); print('Cloud rows:', c.execute('SELECT COUNT(*) FROM measurements').fetchone()[0]); print(c.execute('SELECT id, team_id, room_id, temperature_c, humidity_pct, co2_sim_ppm, air_quality_class FROM measurements ORDER BY id DESC LIMIT 5').fetchall())"
```

You can also inspect the Fog synchronization state from the `fog` folder:

```powershell
py -c "import sqlite3; c=sqlite3.connect('airquality.db'); print(c.execute('SELECT id, cloud_synced, cloud_synced_at_utc, cloud_last_error FROM measurements ORDER BY id DESC LIMIT 10').fetchall())"
```

`cloud_synced = 1` means the Cloud endpoint accepted the Fog row. If `cloud_synced = 0`, inspect `cloud_last_error`; the row remains in Fog and is retried by the worker.

## API contract

- `GET /health` – Cloud service and DB health.
- `POST /api/v1/measurements` – Fog ingestion endpoint. Requires `X-API-Key` and a valid measurement JSON object, including `fog_row_id`.
- `GET /api/v1/summary` – record count and most recent measurement.
- `GET /api/v1/measurements?limit=50` – recent measurements, maximum 500.
- `GET /docs` – interactive OpenAPI/Swagger documentation.

The API key is passed as an environment variable to both processes. The fallback key shown above is for local development only. Do not expose this development configuration to the Internet; use a unique secret, HTTPS/TLS, access controls, firewall rules, and a managed deployment configuration for any externally hosted demonstration.

## Current prototype limitations

- At this stage, “Cloud” means a separate REST application running locally on the same computer as Fog. The service boundary and HTTP REST flow are real, but a remote cloud deployment has not yet been done.
- The Edge uses Wokwi sensor simulation. Sensor values are `[I]` indicative simulator values; the potentiometer-derived CO₂ value is simulated and not a physical CO₂ measurement.
- The Edge classifier is still a temporary demonstration rule, not the trained AI model.
- Public EMQX MQTT is being used for the first connectivity demonstration. Complete MQTT authentication/ACL and TLS evidence remains a separate security task.
- Dashboard charts, model training/retraining and remote hosting can be added after this ingestion pipeline is confirmed.
