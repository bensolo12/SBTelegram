#include <dummy.h>

#include <WiFi.h>
#include <WebSockets_Generic.h>
#include <WebSocketsClient_Generic.h>
#include <stdio.h>

const char* WIFI_SSID = "Smallacres Wifi";
const char* WIFI_PASSWORD = "01202420560";
const char* SERVER_HOST = "74.220.51.0/24";
const uint16_t SERVER_PORT = 8080;
const char* SERVER_PATH = "/buttons";

constexpr uint8_t BUTTON_PINS[] = {18, 19, 21, 22};
constexpr unsigned long DEBOUNCE_MS = 35;
constexpr size_t BUTTON_COUNT = sizeof(BUTTON_PINS) / sizeof(BUTTON_PINS[0]);

struct ButtonState {
  bool stableHigh;
  bool lastReadingHigh;
  unsigned long lastChangeAt;
};

ButtonState buttonStates[BUTTON_COUNT];
WebSocketsClient webSocket;

void onWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
  (void)payload;
  (void)length;
  if (type == WStype_DISCONNECTED) {
    Serial.println("Button input server disconnected.");
  } else if (type == WStype_CONNECTED) {
    Serial.println("Button input server connected.");
  }
}

void connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  Serial.print("ESP-32 IP address: ");
  Serial.println(WiFi.localIP());
}

void sendButtonPress(uint8_t pin) {
  char message[40];
  const int length = snprintf(
      message,
      sizeof(message),
      "{\"type\":\"button\",\"pin\":%u}",
      static_cast<unsigned int>(pin));
  if (length <= 0 || static_cast<size_t>(length) >= sizeof(message)) {
    Serial.println("Could not format button event.");
    return;
  }
  if (!webSocket.sendTXT(message)) {
    Serial.println("Could not send button event; the WebSocket is not connected.");
  }
}

void setup() {
  Serial.begin(115200);
  for (size_t i = 0; i < BUTTON_COUNT; ++i) {
    pinMode(BUTTON_PINS[i], INPUT_PULLUP);
    const bool readingHigh = digitalRead(BUTTON_PINS[i]) == HIGH;
    buttonStates[i] = {readingHigh, readingHigh, millis()};
  }

  connectWiFi();
  webSocket.begin(SERVER_HOST, SERVER_PORT, SERVER_PATH);
  webSocket.onEvent(onWebSocketEvent);
  webSocket.setReconnectInterval(5000);
}

void loop() {
  webSocket.loop();

  if (WiFi.status() != WL_CONNECTED) {
    connectWiFi();
  }

  const unsigned long now = millis();
  for (size_t i = 0; i < BUTTON_COUNT; ++i) {
    ButtonState& button = buttonStates[i];
    const bool readingHigh = digitalRead(BUTTON_PINS[i]) == HIGH;
    if (readingHigh != button.lastReadingHigh) {
      button.lastReadingHigh = readingHigh;
      button.lastChangeAt = now;
    }

    if (readingHigh != button.stableHigh &&
        now - button.lastChangeAt >= DEBOUNCE_MS) {
      button.stableHigh = readingHigh;
      if (!button.stableHigh) {
        sendButtonPress(BUTTON_PINS[i]);
      }
    }
  }
}
