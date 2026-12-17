
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>

#include <WiFi.h>
#include <WebSockets_Generic.h>
#include <WebSocketsClient_Generic.h>

const char* WIFI_SSID = "Smallacres Wifi";
const char* WIFI_PASSWORD = "01202420560";
const char* SERVER_HOST = "https://sbtelegram.onrender.com/";
const uint16_t SERVER_PORT = 443;
const char* SERVER_PATH = "/device";
const char* DEVICE_ROOM = "123456789123456789123456789123456789";
const char* SERVER_CA_CERT = R"EOF(
PASTE THE SERVER'S TRUSTED ROOT CA PEM HERE
)EOF";

const int LEFT_PIN = 18;
const int RIGHT_PIN = 19;
const int UP_PIN = 21;
const int DOWN_PIN = 22;

const unsigned long debounceDelay = 40;
const size_t sequenceLength = 3;
const size_t maxMessageLength = 160;

struct Button {
  int pin;
  char direction;
  bool lastReading;
  bool stableState;
  unsigned long lastDebounceTime;
};

Button buttons[] = {
  {UP_PIN, 'U', HIGH, HIGH, 0},
  {DOWN_PIN, 'D', HIGH, HIGH, 0},
  {LEFT_PIN, 'L', HIGH, HIGH, 0},
  {RIGHT_PIN, 'R', HIGH, HIGH, 0}
};

const size_t buttonCount = sizeof(buttons) / sizeof(buttons[0]);

struct CharacterCode {
  const char* sequence;
  char character;
};

const CharacterCode characterCodes[] = {
  {"RRR", 'a'}, {"RRL", 'b'}, {"RLR", 'c'}, {"LRR", 'd'},
  {"LLR", 'e'}, {"LLL", 'f'}, {"RLL", 'g'}, {"LRL", 'h'},
  {"UDU", 'i'}, {"DUD", 'j'}, {"UUD", 'k'}, {"DDU", 'l'},
  {"UDD", 'm'}, {"DUU", 'n'}, {"UUR", 'o'}, {"DDR", 'p'},
  {"UDL", 'q'}, {"DUR", 'r'}, {"ULD", 's'}, {"DRU", 't'},
  {"ULL", 'u'}, {"LUU", 'v'}, {"URR", 'w'}, {"RUU", 'x'},
  {"URL", 'y'}, {"LUD", 'z'},
  {"UUL", '0'}, {"UDR", '1'}, {"ULU", '2'}, {"ULR", '3'},
  {"URU", '4'}, {"URD", '5'}, {"DUL", '6'}, {"DDL", '7'},
  {"DLU", '8'}, {"DLD", '9'},
  {"DLL", '.'}, {"DLR", ','}, {"DRD", '?'}, {"DRL", '!'},
  {"DRR", '\''}, {"DDD", ' '}
};

const size_t characterCodeCount =
    sizeof(characterCodes) / sizeof(characterCodes[0]);
char sequence[sequenceLength + 1] = {};
size_t sequencePosition = 0;
bool shiftNextCharacter = false;
char messageBuffer[maxMessageLength + 1] = {};
size_t messageLength = 0;
size_t pendingLength = 0;
uint32_t pendingMessageId = 0;
uint32_t lastReceivedMessageId = 0;
bool pendingMessage = false;
bool pendingNeedsSend = false;
bool deviceJoined = false;
bool peerConnected = false;
unsigned long lastWiFiAttempt = 0;

WebSocketsClient webSocket;

void transmitPendingMessage() {
  if (!pendingMessage || !pendingNeedsSend || !deviceJoined || !peerConnected ||
      !webSocket.isConnected()) {
    return;
  }

  char payload[2 * maxMessageLength + 64];
  int payloadLength = snprintf(
      payload,
      sizeof(payload),
      "{\"type\":\"message\",\"id\":%lu,\"text\":\"",
      static_cast<unsigned long>(pendingMessageId));
  if (payloadLength <= 0 || static_cast<size_t>(payloadLength) >= sizeof(payload)) {
    Serial.println("Could not format message for delivery.");
    return;
  }

  size_t position = static_cast<size_t>(payloadLength);
  for (size_t i = 0; i < pendingLength; ++i) {
    const char character = messageBuffer[i];
    if (character == '"' || character == '\\') {
      if (position + 1 >= sizeof(payload)) {
        Serial.println("Message is too long to format.");
        return;
      }
      payload[position++] = '\\';
    }
    if (position + 2 >= sizeof(payload)) {
      Serial.println("Message is too long to format.");
      return;
    }
    payload[position++] = character;
  }
  payload[position++] = '"';
  payload[position++] = '}';
  payload[position] = '\0';

  if (webSocket.sendTXT(payload)) {
    pendingNeedsSend = false;
    Serial.println("Waiting for delivery confirmation...");
  } else {
    pendingNeedsSend = false;
    Serial.println("Could not send message; it remains queued for reconnect.");
  }
}

void handleServerMessage(uint8_t* payload, size_t length) {
  char message[2 * maxMessageLength + 128];
  if (length >= sizeof(message)) {
    Serial.println("Server response was too large.");
    return;
  }
  memcpy(message, payload, length);
  message[length] = '\0';

  if (strncmp(message, "{\"type\":\"joined\"", 16) == 0) {
    deviceJoined = true;
    peerConnected = strstr(message, "\"peerConnected\":true") != NULL;
    Serial.println(peerConnected
        ? "Connected to the server and peer device."
        : "Connected to the server; waiting for the peer device.");
    if (pendingMessage) {
      pendingNeedsSend = true;
      transmitPendingMessage();
    }
    return;
  }

  if (strcmp(message, "{\"type\":\"peer-joined\"}") == 0) {
    peerConnected = true;
    Serial.println("Peer device connected.");
    if (pendingMessage) {
      pendingNeedsSend = true;
      transmitPendingMessage();
    }
    return;
  }

  if (strcmp(message, "{\"type\":\"peer-left\"}") == 0) {
    peerConnected = false;
    Serial.println("Peer device disconnected.");
    return;
  }

  unsigned long deliveredId = 0;
  if (sscanf(message, "{\"type\":\"delivered\",\"id\":%lu}", &deliveredId) == 1) {
    if (pendingMessage && deliveredId == pendingMessageId) {
      const size_t remainingLength = messageLength - pendingLength;
      memmove(messageBuffer, messageBuffer + pendingLength, remainingLength);
      messageLength = remainingLength;
      messageBuffer[messageLength] = '\0';
      pendingLength = 0;
      pendingMessage = false;
      pendingNeedsSend = false;
      Serial.println("Message delivered.");
    }
    return;
  }

  unsigned long receivedId = 0;
  if (sscanf(message, "{\"type\":\"message\",\"id\":%lu,", &receivedId) == 1) {
    if (receivedId == lastReceivedMessageId) {
      return;
    }
    const char* textMarker = strstr(message, ",\"text\":\"");
    if (textMarker == NULL) {
      Serial.println("Received a malformed message.");
      return;
    }
    const char* text = textMarker + 9;
    const size_t textLength = strlen(text);
    if (textLength < 2 || text[textLength - 2] != '"' || text[textLength - 1] != '}') {
      Serial.println("Received a malformed message.");
      return;
    }
    lastReceivedMessageId = static_cast<uint32_t>(receivedId);
    Serial.print("Received: ");
    Serial.write(reinterpret_cast<const uint8_t*>(text), textLength - 2);
    Serial.println();
    return;
  }

  Serial.print("Server: ");
  Serial.println(message);
}

void onWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
  if (type == WStype_DISCONNECTED) {
    deviceJoined = false;
    peerConnected = false;
    Serial.println("Disconnected from message server.");
  } else if (type == WStype_CONNECTED) {
    char joinMessage[96];
    const int length = snprintf(
        joinMessage,
        sizeof(joinMessage),
        "{\"type\":\"join\",\"room\":\"%s\"}",
        DEVICE_ROOM);
    if (length <= 0 || static_cast<size_t>(length) >= sizeof(joinMessage)) {
      Serial.println("Could not format device room join request.");
      return;
    }
    if (!webSocket.sendTXT(joinMessage)) {
      Serial.println("Could not join the device room.");
    }
  } else if (type == WStype_TEXT) {
    handleServerMessage(payload, length);
  }
}

void sendCurrentMessage() {
  if (messageLength == 0) {
    Serial.println("No message to send.");
    return;
  }
  if (pendingMessage) {
    Serial.println("A message is still awaiting delivery; wait before sending another.");
    return;
  }

  pendingMessage = true;
  pendingNeedsSend = true;
  pendingLength = messageLength;
  pendingMessageId = esp_random();
  if (pendingMessageId == 0) {
    pendingMessageId = 1;
  }

  if (!deviceJoined || !peerConnected) {
    Serial.println("Message queued; waiting for the peer device.");
    return;
  }
  transmitPendingMessage();
}

void processSequence() {
  sequence[sequenceLength] = '\0';

  if (strcmp(sequence, "RRU") == 0) {
    shiftNextCharacter = true;
    //Serial.println("Shift ready");
  } else if (strcmp(sequence, "UUU") == 0) {
    shiftNextCharacter = false;
    sendCurrentMessage();
  } else {
    bool recognized = false;
    for (size_t i = 0; i < characterCodeCount; i++) {
      if (strcmp(sequence, characterCodes[i].sequence) == 0) {
        char character = characterCodes[i].character;
        if (shiftNextCharacter && character >= 'a' && character <= 'z') {
          character -= 'a' - 'A';
        }
        shiftNextCharacter = false;
        Serial.print(character);
        if (messageLength < maxMessageLength) {
          messageBuffer[messageLength++] = character;
          messageBuffer[messageLength] = '\0';
        } else {
          Serial.println("\nMessage limit reached (160 characters).");
        }
        recognized = true;
        break;
      }
    }

    if (!recognized) {
      //Serial.print("Unrecognized sequence: ");
      Serial.println(sequence);
    }
  }

  sequencePosition = 0;
}

void registerDirection(char direction) {
  sequence[sequencePosition++] = direction;
  if (sequencePosition == sequenceLength) {
    processSequence();
  }
}

void setup() {
  Serial.begin(115200);

  for (int i = 0; i < buttonCount; i++) {
    pinMode(buttons[i].pin, INPUT_PULLUP);
  }

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  Serial.print("Wi-Fi connected: ");
  Serial.println(WiFi.localIP());

  webSocket.onEvent(onWebSocketEvent);
  webSocket.beginSslWithCA(
      SERVER_HOST,
      SERVER_PORT,
      SERVER_PATH,
      SERVER_CA_CERT);
  webSocket.setReconnectInterval(5000);
  Serial.println("Enter three directions per character. UUU sends the message.");
}

void loop() {
  webSocket.loop();

  unsigned long currentTime = millis();
  if (WiFi.status() != WL_CONNECTED &&
      currentTime - lastWiFiAttempt >= 10000) {
    lastWiFiAttempt = currentTime;
    WiFi.reconnect();
  }

  transmitPendingMessage();

  for (int i = 0; i < buttonCount; i++) {
    bool reading = digitalRead(buttons[i].pin);

    if (reading != buttons[i].lastReading) {
      buttons[i].lastDebounceTime = currentTime;
    }

    if (currentTime - buttons[i].lastDebounceTime > debounceDelay) {
      if (reading != buttons[i].stableState) {
        buttons[i].stableState = reading;

        if (buttons[i].stableState == LOW) {
          registerDirection(buttons[i].direction);
        }
      }
    }

    buttons[i].lastReading = reading;
  }
}
