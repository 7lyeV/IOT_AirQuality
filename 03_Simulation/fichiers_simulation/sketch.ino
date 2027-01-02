/*
 * Wokwi Web entrypoint trampoline ONLY.
 *
 * Wokwi Web compiles ESP32 projects with /esp32/hardware/esp32/4.0.0/cores/esp32/main.cpp,
 * which already defines app_main() and calls setup()/loop().
 * All AirQuality logic, sensors, FreeRTOS tasks/queues, TinyML INT8, and ESP-MQTT
 * remain 100% pure ESP-IDF inside main.c (airquality_app_main).
 */
#include <Arduino.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"

extern "C" void airquality_app_main(void);

void setup()
{
    Serial.begin(115200);
    delay(200);
    Serial.println("[BOOT] AirQuality setup() entered");
    esp_log_level_set("*", ESP_LOG_INFO);
    airquality_app_main();
}

void loop()
{
    vTaskDelay(portMAX_DELAY);
}
