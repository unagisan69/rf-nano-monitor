// SPDX-License-Identifier: GPL-2.0-or-later
#include <SPI.h>
#include <RF24.h>

// Pace telemetry for USB-serial bridges that lose long buffered bursts.
class TelemetryPrint : public Print {
 public:
  size_t write(uint8_t c) override {
    Serial.write(c);
    Serial.flush();
    delayMicroseconds(200);
    return 1;
  }
} telemetry;

RF24 radio(7, 8); // RF-Nano V3: CE, CSN
const uint8_t CHANNELS = 84;
const uint8_t SAMPLES = 16;
const uint8_t TEST_CHANNEL = 40;
const uint8_t TEST_ADDRESS[6] = "LAB01";
uint8_t hits[CHANNELS];
uint32_t sequence = 0;
uint32_t lastHello = 0;
uint32_t nextPacket = 0;
uint32_t cooldownUntil = 0;
uint8_t remaining = 0;
uint8_t packetNumber = 0;
bool healthy = false;
uint32_t lastInit = 0;
uint32_t initAttempts = 0;
char command[32];
uint8_t commandLength = 0;

void hello() {
  telemetry.print(F("{\"type\":\"hello\",\"schema\":1,\"firmware\":\"1.0.1\",\"radio_ok\":"));
  telemetry.print(healthy ? F("true") : F("false"));
  telemetry.print(F(",\"plus_variant\":"));
  telemetry.print(healthy && radio.isPVariant() ? F("true") : F("false"));
  telemetry.print(F(",\"init_attempts\":"));
  telemetry.print(initAttempts);
  telemetry.print(F(",\"uptime_ms\":"));
  telemetry.print(millis());
  telemetry.print(F(",\"ce\":7,\"csn\":8,\"first_mhz\":2400,\"channels\":84,\"samples\":16,\"threshold_dbm\":-64,\"mode\":\""));
  telemetry.print(remaining ? F("packet_test") : F("passive"));
  telemetry.println(F("\"}"));
  lastHello = millis();
}

void configureMonitor() {
  radio.stopListening();
  radio.setAutoAck(false); // Passive sampling never sends acknowledgments.
  radio.setRetries(0, 0);
  radio.setPALevel(RF24_PA_MIN);
  radio.setDataRate(RF24_1MBPS);
  radio.disableCRC();
  radio.flush_tx();
  radio.flush_rx();
}

void initializeRadio() {
  lastInit = millis();
  ++initAttempts;
  healthy = radio.begin() && radio.isChipConnected();
  if (healthy) {
    radio.stopConstCarrier();
    configureMonitor();
    radio.setChannel(37);
    healthy = radio.getChannel() == 37;
  }
}

void acceptCommand() {
  if (!strcmp(command, "HELLO")) hello();
  else if (!strcmp(command, "CANCEL")) {
    remaining = 0;
    configureMonitor();
    telemetry.println(F("{\"type\":\"test_end\",\"reason\":\"cancelled\"}"));
  } else if (!strcmp(command, "TEST10") && healthy) {
    if (remaining || (int32_t)(millis() - cooldownUntil) < 0) {
      telemetry.println(F("{\"type\":\"error\",\"message\":\"Test busy or cooling down (30 seconds)\"}"));
      return;
    }
    remaining = 10;
    packetNumber = 0;
    nextPacket = millis();
    cooldownUntil = millis() + 40000UL;
    telemetry.println(F("{\"type\":\"test_start\",\"packets\":10,\"interval_ms\":1000,\"channel\":40,\"address\":\"LAB01\",\"power\":\"minimum\"}"));
  }
}

void serviceSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      command[commandLength] = 0;
      acceptCommand();
      commandLength = 0;
    } else if (c != '\r') {
      if (commandLength < sizeof(command) - 1) command[commandLength++] = c;
      else commandLength = 0;
    }
  }
}

void sendTestPacket() {
  if ((int32_t)(millis() - nextPacket) < 0) return;
  radio.stopListening();
  radio.setChannel(TEST_CHANNEL);
  radio.setPALevel(RF24_PA_MIN);
  radio.setAutoAck(false);
  radio.setRetries(0, 0);
  radio.setCRCLength(RF24_CRC_16);
  radio.setAddressWidth(5);
  radio.setPayloadSize(16);
  radio.openWritingPipe(TEST_ADDRESS);
  char payload[16] = "LABTEST:00";
  ++packetNumber;
  payload[8] = '0' + packetNumber / 10;
  payload[9] = '0' + packetNumber % 10;
  // One short, fixed-format test packet. No auto-ACK, retries or stream mode.
  bool sent = radio.write(payload, sizeof(payload));
  telemetry.print(F("{\"type\":\"tx\",\"packet\":"));
  telemetry.print(packetNumber);
  telemetry.print(F(",\"queued\":"));
  telemetry.print(sent ? F("true") : F("false"));
  telemetry.println(F(",\"delivery_verified\":false}"));
  --remaining;
  nextPacket = millis() + 1000UL;
  if (!remaining) {
    configureMonitor();
    telemetry.println(F("{\"type\":\"test_end\",\"reason\":\"completed\"}"));
  }
}

void setup() {
  Serial.begin(9600);
  delay(200);
  initializeRadio();
  hello();
}

void loop() {
  serviceSerial();
  if (millis() - lastHello > 5000UL) hello();
  if (!healthy) {
    // A transient startup failure must not latch the monitor off forever.
    if (millis() - lastInit >= 2000UL) { initializeRadio(); hello(); }
    delay(100);
    return;
  }
  if (remaining) { sendTestPacket(); delay(2); return; }
  memset(hits, 0, sizeof(hits));
  for (uint8_t pass = 0; pass < SAMPLES; ++pass) {
    for (uint8_t channel = 0; channel < CHANNELS; ++channel) {
      radio.setChannel(channel);
      radio.startListening();
      delayMicroseconds(200); // RX settling plus power-detector observation.
      if (radio.testRPD()) ++hits[channel];
      radio.stopListening();
    }
    serviceSerial();
    if (remaining) return;
  }
  telemetry.print(F("{\"type\":\"scan\",\"seq\":"));
  telemetry.print(sequence++);
  telemetry.print(F(",\"samples\":16,\"hits\":["));
  for (uint8_t i = 0; i < CHANNELS; ++i) {
    if (i) telemetry.print(',');
    telemetry.print(hits[i]);
  }
  telemetry.println(F("]}"));
}
