FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/app/data/airquality.db \
    MQTT_BROKER=mosquitto \
    MQTT_PORT=1883 \
    CLOUD_BASE_URL=http://cloud:8000

WORKDIR /app

RUN pip install --no-cache-dir \
    "paho-mqtt>=2.1.0,<3" \
    "requests>=2.31.0" \
    "numpy>=2.0.0" \
    "pandas>=2.2.0" \
    "joblib>=1.4.0" \
    "scikit-learn==1.9.1"

COPY . .

RUN mkdir -p /app/data

CMD ["python", "main.py"]
