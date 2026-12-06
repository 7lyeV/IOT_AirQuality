"""AirQuality Fog MQTT receiver with SQLite persistence.

Subscribes to the same public EMQX topic used by the Wokwi ESP32 starter.
This is a development/demo receiver: use authenticated TLS MQTT for final security tests.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from datetime import datetime, timezone
from typing import Any

import paho.mqtt.client as mqtt

MQTT_HOST = os.getenv("MQTT_HOST", "broker.emqx.io")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_TOPIC = os.getenv("MQTT_TOPIC", "m2i2a/equipe02/edge/mesures")
MQTT_CLIENT_ID = os.getenv("MQTT_CLIENT_ID", "airquality-equipe02-fog")
DB_PATH = os.getenv("DB_PATH", "airquality.db")
CLOUD_API_URL = os.getenv("CLOUD_API_URL", "http://127.0.0.1:8000/api/v1/measurements")
# Demo-only fallback: use the same value in the Cloud process, then replace it for shared deployment.
CLOUD_API_KEY = os.getenv("CLOUD_API_KEY", "dev-airquality-team02-change-me")
CLOUD_SYNC_INTERVAL_SECONDS = float(os.getenv("CLOUD_SYNC_INTERVAL_SECONDS", "5"))
CLOUD_SYNC_TIMEOUT_SECONDS = float(os.getenv("CLOUD_SYNC_TIMEOUT_SECONDS", "4"))
MODEL_PATH = Path(os.getenv(
    "FOG_MODEL_PATH",
    str(Path(__file__).resolve().parent / "models" / "model_fog_random_forest.joblib"),
))
FEATURE_COLUMNS = ["temperature_x10", "humidity_x10", "light_raw", "co2_sim_ppm_x10"]
CLASS_NAMES = {0: "GOOD", 1: "MEDIUM", 2: "BAD"}
FOG_MODEL = None


def load_fog_model() -> None:
    """Load the trained Random Forest once at Fog startup."""
    global FOG_MODEL
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Fog Random Forest not found: {MODEL_PATH}")
    FOG_MODEL = joblib.load(MODEL_PATH)
    log.info("Fog AI model loaded: %s (%s bytes)", MODEL_PATH, MODEL_PATH.stat().st_size)


def classify_at_fog(data: dict[str, Any]) -> tuple[str, float]:
    """Run the RF model using the exact feature order and x10 scaling used in training."""
    if FOG_MODEL is None:
        raise RuntimeError("Fog model has not been loaded")
    required = ("temperature_c", "humidity_pct", "light_raw", "co2_sim_ppm")
    missing = [key for key in required if data.get(key) is None]
    if missing:
        raise ValueError(f"Missing Fog AI features: {', '.join(missing)}")
    features = pd.DataFrame([{
        "temperature_x10": int(round(float(data["temperature_c"]) * 10)),
        "humidity_x10": int(round(float(data["humidity_pct"]) * 10)),
        "light_raw": int(data["light_raw"]),
        "co2_sim_ppm_x10": int(round(float(data["co2_sim_ppm"]) * 10)),
    }], columns=FEATURE_COLUMNS).astype(np.int16)
    predicted_id = int(FOG_MODEL.predict(features)[0])
    class_name = CLASS_NAMES[predicted_id]
    confidence = float(np.max(FOG_MODEL.predict_proba(features)[0]))
    return class_name, confidence

sync_event = threading.Event()
stop_event = threading.Event()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("airquality-fog")


def initialize_database() -> None:
    """Create the measurements table if it does not already exist."""
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS measurements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at_utc TEXT NOT NULL,
                team_id TEXT,
                room_id TEXT,
                device_id TEXT,
                uptime_ms INTEGER,
                temperature_c REAL,
                humidity_pct REAL,
                light_raw INTEGER,
                co2_sim_raw INTEGER,
                co2_sim_ppm REAL,
                air_quality_class TEXT,
                fog_ai_class TEXT,
                fog_ai_confidence REAL,
                fog_ai_model TEXT,
                raw_json TEXT NOT NULL
            )
            """
        )
        # Safe schema migration for an existing Fog database created before Cloud sync was added.
        existing_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(measurements)").fetchall()
        }
        if "fog_ai_class" not in existing_columns:
            connection.execute("ALTER TABLE measurements ADD COLUMN fog_ai_class TEXT")
        if "fog_ai_confidence" not in existing_columns:
            connection.execute("ALTER TABLE measurements ADD COLUMN fog_ai_confidence REAL")
        if "fog_ai_model" not in existing_columns:
            connection.execute("ALTER TABLE measurements ADD COLUMN fog_ai_model TEXT")
        if "cloud_synced" not in existing_columns:
            connection.execute("ALTER TABLE measurements ADD COLUMN cloud_synced INTEGER NOT NULL DEFAULT 0")
        if "cloud_synced_at_utc" not in existing_columns:
            connection.execute("ALTER TABLE measurements ADD COLUMN cloud_synced_at_utc TEXT")
        if "cloud_last_error" not in existing_columns:
            connection.execute("ALTER TABLE measurements ADD COLUMN cloud_last_error TEXT")
        connection.commit()


def store_measurement(data: dict[str, Any]) -> int:
    """Persist one validated JSON message and return its SQLite row ID."""
    required = ("team_id", "room_id", "device_id", "uptime_ms")
    missing = [field for field in required if field not in data]
    if missing:
        raise ValueError(f"Missing required fields: {', '.join(missing)}")

    received_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    raw_json = json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    with sqlite3.connect(DB_PATH) as connection:
        cursor = connection.execute(
            """
            INSERT INTO measurements (
                received_at_utc, team_id, room_id, device_id, uptime_ms,
                temperature_c, humidity_pct, light_raw, co2_sim_raw,
                co2_sim_ppm, air_quality_class, fog_ai_class, fog_ai_confidence,
                fog_ai_model, raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                received_at,
                str(data.get("team_id")),
                str(data.get("room_id")),
                str(data.get("device_id")),
                int(data["uptime_ms"]),
                data.get("temperature_c"),
                data.get("humidity_pct"),
                data.get("light_raw"),
                data.get("co2_sim_raw"),
                data.get("co2_sim_ppm"),
                data.get("air_quality_class"),
                data.get("fog_ai_class"),
                data.get("fog_ai_confidence"),
                data.get("fog_ai_model"),
                raw_json,
            ),
        )
        connection.commit()
        return int(cursor.lastrowid)



def get_pending_cloud_rows(limit: int = 25) -> list[sqlite3.Row]:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            """SELECT id, received_at_utc, raw_json
               FROM measurements WHERE cloud_synced = 0
               ORDER BY id ASC LIMIT ?""",
            (limit,),
        ).fetchall()


def update_cloud_sync_status(
    row_id: int,
    *,
    synced: bool,
    error: str | None = None,
) -> None:
    synced_at = datetime.now(timezone.utc).isoformat(timespec="seconds") if synced else None
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """UPDATE measurements
               SET cloud_synced = ?, cloud_synced_at_utc = ?, cloud_last_error = ?
               WHERE id = ?""",
            (1 if synced else 0, synced_at, error, row_id),
        )
        connection.commit()


def forward_pending_to_cloud() -> None:
    """Forward locally persisted Fog rows to Cloud; retain rows until Cloud confirms."""
    pending = get_pending_cloud_rows()
    for row in pending:
        try:
            data = json.loads(row["raw_json"])
            data["fog_row_id"] = int(row["id"])
            data["fog_received_at_utc"] = row["received_at_utc"]
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            request = Request(
                CLOUD_API_URL,
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "X-API-Key": CLOUD_API_KEY,
                },
                method="POST",
            )
            with urlopen(request, timeout=CLOUD_SYNC_TIMEOUT_SECONDS) as response:
                response_body = response.read().decode("utf-8")
                if not 200 <= response.status < 300:
                    raise RuntimeError(f"Cloud returned HTTP {response.status}: {response_body}")
                result = json.loads(response_body) if response_body else {}

            update_cloud_sync_status(int(row["id"]), synced=True)
            log.info(
                "Cloud sync OK | Fog row=%s | Cloud measurement=%s | status=%s",
                row["id"],
                result.get("measurement_id", "?"),
                result.get("status", "accepted"),
            )
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, RuntimeError) as exc:
            message = str(exc)[:500]
            update_cloud_sync_status(int(row["id"]), synced=False, error=message)
            log.warning(
                "Cloud sync pending | Fog row=%s | %s. The row remains safely stored in Fog; will retry.",
                row["id"],
                message,
            )
            # Preserve order and avoid repeatedly hitting an unavailable Cloud endpoint.
            break


def cloud_sync_worker() -> None:
    log.info("Cloud REST target: %s", CLOUD_API_URL)
    log.info("Cloud sync worker started; unsynced Fog rows will be retried automatically.")
    while not stop_event.is_set():
        sync_event.wait(timeout=CLOUD_SYNC_INTERVAL_SECONDS)
        sync_event.clear()
        if stop_event.is_set():
            break
        forward_pending_to_cloud()


def on_connect(
    client: mqtt.Client,
    userdata: object,
    flags: mqtt.ConnectFlags,
    reason_code: mqtt.ReasonCode,
    properties: mqtt.Properties | None,
) -> None:
    if reason_code.is_failure:
        log.error("MQTT connection failed: %s", reason_code)
        return

    log.info("Connected to MQTT broker %s:%s", MQTT_HOST, MQTT_PORT)
    result, mid = client.subscribe(MQTT_TOPIC, qos=0)
    if result == mqtt.MQTT_ERR_SUCCESS:
        log.info("Subscribed to %s (QoS 0, message id=%s)", MQTT_TOPIC, mid)
    else:
        log.error("Subscribe request failed: rc=%s", result)


def on_message(
    client: mqtt.Client,
    userdata: object,
    message: mqtt.MQTTMessage,
) -> None:
    try:
        payload = message.payload.decode("utf-8")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")

        fog_class, fog_confidence = classify_at_fog(data)
        data["fog_ai_class"] = fog_class
        data["fog_ai_confidence"] = round(fog_confidence, 6)
        data["fog_ai_model"] = "RandomForestClassifier"
        row_id = store_measurement(data)
        log.info(
            "Stored row=%s | team=%s | room=%s | device=%s | t=%s C | RH=%s%% | CO2(sim)=%s ppm | Edge=%s | Fog RF=%s (confidence=%.3f)",
            row_id,
            data.get("team_id"),
            data.get("room_id"),
            data.get("device_id"),
            data.get("temperature_c"),
            data.get("humidity_pct"),
            data.get("co2_sim_ppm"),
            data.get("air_quality_class"),
            fog_class,
            fog_confidence,
        )
        sync_event.set()
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
        log.warning("Rejected message on %s: %s", message.topic, exc)


def on_disconnect(
    client: mqtt.Client,
    userdata: object,
    disconnect_flags: mqtt.DisconnectFlags,
    reason_code: mqtt.ReasonCode,
    properties: mqtt.Properties | None,
) -> None:
    if reason_code.is_failure:
        log.warning("Unexpected MQTT disconnect: %s; client will reconnect", reason_code)
    else:
        log.info("Disconnected from MQTT broker")


def main() -> None:
    load_fog_model()
    initialize_database()
    log.info("Database ready: %s", os.path.abspath(DB_PATH))
    log.info("Broker: %s:%s | Topic: %s", MQTT_HOST, MQTT_PORT, MQTT_TOPIC)
    log.info("Cloud API: %s", CLOUD_API_URL)

    worker = threading.Thread(target=cloud_sync_worker, name="cloud-sync", daemon=True)
    worker.start()

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=MQTT_CLIENT_ID,
        protocol=mqtt.MQTTv311,
    )
    client.on_connect = on_connect
    client.on_message = on_message
    client.on_disconnect = on_disconnect
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    try:
        client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
        log.info("Waiting for Edge measurements. Press Ctrl+C to stop.")
        client.loop_forever()
    except KeyboardInterrupt:
        log.info("Stopping Fog receiver...")
    except OSError as exc:
        log.exception("Could not connect to MQTT broker: %s", exc)
        raise
    finally:
        stop_event.set()
        sync_event.set()
        worker.join(timeout=3)
        client.disconnect()


if __name__ == "__main__":
    main()
