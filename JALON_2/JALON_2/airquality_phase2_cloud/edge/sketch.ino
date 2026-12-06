#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include "DHTesp.h"
#include <math.h>

// AirQuality - Phase 2 starter
// Edge: ESP32 + FreeRTOS tasks + queue + software timer + MQTT
// IMPORTANT: all values are simulated by Wokwi. CO2 is a potentiometer proxy.

// ---------- Wi-Fi / MQTT ----------
static const char *WIFI_SSID = "Wokwi-GUEST";
static const char *WIFI_PASSWORD = "";
static const char *MQTT_HOST = "broker.emqx.io";
static const uint16_t MQTT_PORT = 1883;

static const char *TEAM_ID = "equipe02";
static const char *ROOM_ID = "room01";
static const char *DEVICE_ID = "esp32-edge-01";
static const char *TOPIC_MEASUREMENTS = "m2i2a/equipe02/edge/mesures";
static const char *TOPIC_CLASSIFICATION = "m2i2a/equipe02/edge/classe";

// ---------- Hardware pins ----------
static constexpr uint8_t DHT_PIN = 15;
static constexpr uint8_t LDR_PIN = 34;  // ADC1 input
static constexpr uint8_t CO2_POT_PIN = 35; // ADC1 input; simulated CO2 control

// Dossier choice: 0.2 Hz = one sample every 5 seconds.
static constexpr uint32_t SAMPLE_PERIOD_MS = 5000;
static constexpr uint32_t WIFI_RETRY_MS = 5000;
static constexpr uint32_t MQTT_RETRY_MS = 3000;
static constexpr uint16_t MQTT_BUFFER_SIZE = 1024;

// Temporary demo-only mapping. These are NOT validated thresholds and are NOT
// the final trained AI model. Replace in the AI integration phase.
static constexpr float CO2_SIM_MIN_PPM = 400.0f;
static constexpr float CO2_SIM_MAX_PPM = 2000.0f;
static constexpr float DEMO_GOOD_MAX_PPM = 1000.0f;
static constexpr float DEMO_MEDIUM_MAX_PPM = 1500.0f;

struct SensorSample {
  uint32_t uptimeMs;
  float temperatureC;
  float humidityPct;
  uint16_t lightRaw;
  uint16_t co2PotRaw;
  float co2SimPpm;
};

struct InferenceResult {
  SensorSample sample;
  char airQuality[12];
};

DHTesp dht;
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

QueueHandle_t sampleQueue = nullptr;
QueueHandle_t resultQueue = nullptr;
SemaphoreHandle_t sampleSemaphore = nullptr;
TimerHandle_t sampleTimer = nullptr;

static void sampleTimerCallback(TimerHandle_t timer) {
  (void)timer;
  // FreeRTOS software-timer callback runs in the timer service task.
  if (sampleSemaphore != nullptr) {
    xSemaphoreGive(sampleSemaphore);
  }
}

static void connectWiFiIfNeeded() {
  if (WiFi.status() == WL_CONNECTED) return;

  Serial.println("[NET] Connecting to Wokwi-GUEST...");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD, 6);

  const uint32_t startedAt = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - startedAt < 12000) {
    vTaskDelay(pdMS_TO_TICKS(250));
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[NET] Wi-Fi connected. IP: ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("[NET] Wi-Fi not ready; communication task will retry.");
  }
}

static bool connectMqttIfNeeded() {
  if (mqtt.connected()) return true;
  if (WiFi.status() != WL_CONNECTED) return false;

  String clientId = String(DEVICE_ID) + "-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  Serial.print("[MQTT] Connecting to ");
  Serial.print(MQTT_HOST);
  Serial.print("...");

  // Public broker is used only for the first connectivity demonstration.
  // Do not publish personal data or secrets to this broker.
  const bool connected = mqtt.connect(clientId.c_str());
  Serial.println(connected ? " connected" : " failed");
  return connected;
}

static float mapPotToSimulatedCo2(uint16_t raw) {
  return CO2_SIM_MIN_PPM +
         (static_cast<float>(raw) / 4095.0f) *
             (CO2_SIM_MAX_PPM - CO2_SIM_MIN_PPM);
}

static const char *classifyForPipelineDemo(float co2SimPpm) {
  // Temporary plumbing placeholder only. Not a trained model and not a
  // scientifically validated indoor-air-quality standard.
  if (co2SimPpm < DEMO_GOOD_MAX_PPM) return "GOOD";
  if (co2SimPpm < DEMO_MEDIUM_MAX_PPM) return "MEDIUM";
  return "BAD";
}

// Task 1: sample the three simulated sensor channels when the software timer fires.
static void taskAcquisition(void *parameter) {
  (void)parameter;
  for (;;) {
    if (xSemaphoreTake(sampleSemaphore, portMAX_DELAY) == pdTRUE) {
      TempAndHumidity dhtData = dht.getTempAndHumidity();
      SensorSample sample{};
      sample.uptimeMs = millis();
      sample.temperatureC = dhtData.temperature;
      sample.humidityPct = dhtData.humidity;
      sample.lightRaw = static_cast<uint16_t>(analogRead(LDR_PIN));
      sample.co2PotRaw = static_cast<uint16_t>(analogRead(CO2_POT_PIN));
      sample.co2SimPpm = mapPotToSimulatedCo2(sample.co2PotRaw);

      if (isnan(sample.temperatureC) || isnan(sample.humidityPct)) {
        Serial.println("[ACQ] DHT22 read failed; sample skipped.");
        continue;
      }

      if (xQueueSend(sampleQueue, &sample, pdMS_TO_TICKS(100)) != pdPASS) {
        Serial.println("[ACQ] WARNING: sample queue full; sample dropped.");
      } else {
        Serial.printf("[ACQ] t=%.1f C | RH=%.1f %% | light=%u | CO2(sim)=%.0f ppm\n",
                      sample.temperatureC, sample.humidityPct,
                      sample.lightRaw, sample.co2SimPpm);
      }
    }
  }
}

// Task 2: temporary classifier keeps the three-task pipeline operational.
// Replace this function with the exported Edge model in the AI integration phase.
static void taskInference(void *parameter) {
  (void)parameter;
  SensorSample sample{};
  for (;;) {
    if (xQueueReceive(sampleQueue, &sample, portMAX_DELAY) == pdTRUE) {
      InferenceResult result{};
      result.sample = sample;
      snprintf(result.airQuality, sizeof(result.airQuality), "%s",
               classifyForPipelineDemo(sample.co2SimPpm));

      if (xQueueSend(resultQueue, &result, pdMS_TO_TICKS(100)) != pdPASS) {
        Serial.println("[AI] WARNING: result queue full; result dropped.");
      } else {
        Serial.printf("[AI] Provisional class: %s (demo rule, not ML)\n",
                      result.airQuality);
      }
    }
  }
}

static bool publishResult(const InferenceResult &result) {
  JsonDocument doc;
  const SensorSample &s = result.sample;

  doc["schema_version"] = "1.0";
  doc["team_id"] = TEAM_ID;
  doc["room_id"] = ROOM_ID;
  doc["device_id"] = DEVICE_ID;
  doc["uptime_ms"] = s.uptimeMs; // monotonic time since ESP32 boot
  doc["temperature_c"] = s.temperatureC;
  doc["humidity_pct"] = s.humidityPct;
  doc["light_raw"] = s.lightRaw; // raw ADC, not calibrated lux
  doc["co2_sim_raw"] = s.co2PotRaw;
  doc["co2_sim_ppm"] = s.co2SimPpm;
  doc["co2_source"] = "potentiometer_simulation";
  doc["air_quality_class"] = result.airQuality;
  doc["classifier"] = "temporary_demo_thresholds_not_ml";

  JsonObject labels = doc["data_labels"].to<JsonObject>();
  labels["temperature_c"] = "[I] Wokwi simulator";
  labels["humidity_pct"] = "[I] Wokwi simulator";
  labels["light_raw"] = "[I] Wokwi simulator";
  labels["co2_sim_ppm"] = "[I] simulated potentiometer mapping";

  char payload[512];
  const size_t length = serializeJson(doc, payload, sizeof(payload));
  if (length == 0 || length >= sizeof(payload)) {
    Serial.println("[MQTT] JSON serialization failed or payload too large.");
    return false;
  }

  // PubSubClient needs room for the payload PLUS the MQTT header and topic.
  // Its publish() implementation reserves MQTT_MAX_HEADER_SIZE + 2 + topic length.
  const size_t topicLength = strlen(TOPIC_MEASUREMENTS);
  const size_t requiredBuffer = MQTT_MAX_HEADER_SIZE + 2 + topicLength + length;
  Serial.printf("[MQTT] Payload=%u B | topic=%u B | required buffer>=%u B | buffer=%u B\n",
                static_cast<unsigned>(length),
                static_cast<unsigned>(topicLength),
                static_cast<unsigned>(requiredBuffer),
                static_cast<unsigned>(mqtt.getBufferSize()));

  // PubSubClient's publish API sends QoS 0. We will choose a QoS-1-capable
  // client if the final design requires QoS 1 for alert publications.
  const bool published = mqtt.publish(TOPIC_MEASUREMENTS, payload, false);
  if (published) {
    Serial.print("[MQTT] Published: ");
    Serial.println(payload);
  } else {
    Serial.printf("[MQTT] Publish failed (connected=%s, state=%d, payload=%u B, required=%u B, buffer=%u B).\n",
                  mqtt.connected() ? "yes" : "no",
                  mqtt.state(),
                  static_cast<unsigned>(length),
                  static_cast<unsigned>(requiredBuffer),
                  static_cast<unsigned>(mqtt.getBufferSize()));
  }
  return published;
}

// Task 3: maintain connectivity and publish processed samples.
static void taskCommunication(void *parameter) {
  (void)parameter;
  InferenceResult result{};
  bool havePendingResult = false;
  uint32_t lastWiFiAttempt = 0;
  uint32_t lastMqttAttempt = 0;

  for (;;) {
    const uint32_t now = millis();

    if (WiFi.status() != WL_CONNECTED && now - lastWiFiAttempt >= WIFI_RETRY_MS) {
      lastWiFiAttempt = now;
      connectWiFiIfNeeded();
    }

    if (WiFi.status() == WL_CONNECTED && !mqtt.connected() &&
        now - lastMqttAttempt >= MQTT_RETRY_MS) {
      lastMqttAttempt = now;
      connectMqttIfNeeded();
    }

    if (mqtt.connected()) mqtt.loop();

    // Keep one result pending until it is actually accepted by the MQTT client.
    // Additional results remain in the FreeRTOS queue while connectivity is down.
    if (!havePendingResult &&
        xQueueReceive(resultQueue, &result, pdMS_TO_TICKS(200)) == pdTRUE) {
      havePendingResult = true;
    }

    if (havePendingResult && mqtt.connected()) {
      if (publishResult(result)) {
        havePendingResult = false;
      } else {
        // Avoid a tight retry loop if the network or broker temporarily fails.
        vTaskDelay(pdMS_TO_TICKS(250));
      }
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\n=== AirQuality Edge: Phase 2 starter ===");

  analogReadResolution(12);
  dht.setup(DHT_PIN, DHTesp::DHT22);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  if (!mqtt.setBufferSize(MQTT_BUFFER_SIZE)) {
    Serial.println("[FATAL] Could not allocate MQTT packet buffer.");
    while (true) delay(1000);
  }
  Serial.printf("[MQTT] Packet buffer allocated: %u bytes\n",
                static_cast<unsigned>(mqtt.getBufferSize()));

  sampleQueue = xQueueCreate(8, sizeof(SensorSample));
  resultQueue = xQueueCreate(8, sizeof(InferenceResult));
  sampleSemaphore = xSemaphoreCreateBinary();
  sampleTimer = xTimerCreate("sampleTimer",
                             pdMS_TO_TICKS(SAMPLE_PERIOD_MS),
                             pdTRUE,
                             nullptr,
                             sampleTimerCallback);

  if (sampleQueue == nullptr || resultQueue == nullptr ||
      sampleSemaphore == nullptr || sampleTimer == nullptr) {
    Serial.println("[FATAL] FreeRTOS resource creation failed.");
    while (true) delay(1000);
  }

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD, 6);

  // Three required FreeRTOS tasks: acquisition, inference and communication.
  xTaskCreatePinnedToCore(taskAcquisition, "acquisition", 4096, nullptr, 3, nullptr, 1);
  xTaskCreatePinnedToCore(taskInference, "inference", 4096, nullptr, 2, nullptr, 1);
  xTaskCreatePinnedToCore(taskCommunication, "communication", 6144, nullptr, 1, nullptr, 1);

  if (xTimerStart(sampleTimer, 0) != pdPASS) {
    Serial.println("[FATAL] Could not start sample timer.");
  }

  Serial.println("[BOOT] Tasks started. Sampling period: 5000 ms (0.2 Hz).");
}

void loop() {
  // All work is performed by FreeRTOS tasks.
  vTaskDelay(portMAX_DELAY);
}
