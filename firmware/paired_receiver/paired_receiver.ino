// SPDX-License-Identifier: GPL-2.0-or-later
#include <SPI.h>
#include <RF24.h>
RF24 radio(7, 8);
const uint8_t address[6] = "LAB01";
void setup() {
  Serial.begin(9600);
  if (!radio.begin()) { Serial.println(F("Radio unavailable")); while (true) {} }
  radio.setChannel(40);
  radio.setDataRate(RF24_1MBPS);
  radio.setAutoAck(false);
  radio.setCRCLength(RF24_CRC_16);
  radio.setAddressWidth(5);
  radio.setPayloadSize(16);
  radio.openReadingPipe(1, address);
  radio.startListening();
  Serial.println(F("LAB01 receiver ready on 2440 MHz"));
}
void loop() {
  if (radio.available()) {
    char packet[17] = {};
    radio.read(packet, 16);
    Serial.print(millis()); Serial.print(','); Serial.println(packet);
  }
}
