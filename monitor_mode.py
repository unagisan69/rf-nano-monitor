#!/usr/bin/env python3
"""Read-only Scanner Darkly dashboard for the uConsole terminal.

This mode only observes locally available interfaces. It does not inject Wi-Fi,
Bluetooth, NRF24, or SDR traffic.
"""

import argparse
import json
import os
import re
import subprocess
import time

import serial
from serial.tools import list_ports


def nrf_port():
    ports = [p.device for p in list_ports.comports()
             if p.vid == 0x1A86 and p.pid == 0x7523]
    return ports[0] if len(ports) == 1 else (ports[0] if ports else None)


def command(args, timeout=4):
    try:
        return subprocess.run(args, capture_output=True, text=True,
                              timeout=timeout, check=False).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def wifi_devices():
    raw = command(["nmcli", "-t", "-e", "no", "-f", "SSID,SIGNAL,CHAN",
                   "dev", "wifi", "list", "--rescan", "no"])
    rows = []
    for line in raw.splitlines():
        fields = line.split(":")
        if len(fields) >= 3 and fields[0]:
            rows.append({"ssid": fields[0], "signal": fields[1],
                         "channel": fields[2]})
    return rows


def bluetooth_devices():
    raw = command(["bluetoothctl", "devices"], timeout=2)
    return [line for line in raw.splitlines() if line.startswith("Device ")]


def rtl_snapshot():
    # The AIO V2's R820T tuner is sub-GHz capable but cannot cover 2.4 GHz.
    # This is an energy indication, not decoded traffic.
    raw = command(["rtl_power", "-f", "433M:434M:250k", "-g", "0",
                   "-i", "1", "-1"], timeout=8)
    values = []
    for line in raw.splitlines():
        fields = line.split(",")
        for value in fields[6:]:
            try:
                values.append(float(value))
            except ValueError:
                pass
    return max(values) if values else None


def candidates(wifi, bluetooth):
    results = []
    for row in wifi:
        text = row["ssid"].lower()
        if "pwnagotchi" in text:
            results.append("Pwnagotchi candidate via Wi-Fi SSID")
        if "m5" in text or "m5stack" in text:
            results.append("M5Stack candidate via Wi-Fi SSID")
    for line in bluetooth:
        text = line.lower()
        if "flipper" in text:
            results.append("Flipper Zero candidate via Bluetooth name")
        if "pwnagotchi" in text:
            results.append("Pwnagotchi candidate via Bluetooth name")
    return results or ["No known candidate signature observed"]


def draw(scan, wifi, bluetooth, rtl, candidates_seen, port):
    os.system("clear 2>/dev/null || true")
    print("Scanner Darkly — passive monitor mode")
    print("uConsole local observation only; no active probing or transmission")
    print("=" * 72)
    print("NRF24: {}".format("connected" if scan else "waiting"), end="")
    if scan:
        hits = scan.get("hits", [])
        active = sum(1 for hit in hits if hit)
        peak = max(hits) if hits else 0
        print("  port={}  seq={}  active_channels={}/84  peak={}/16".format(
            port, scan.get("seq", "?"), active, peak))
    else:
        print("  port={}".format(port or "not found"))
    print("RTL-SDR (433 MHz): {}".format("peak {:.1f} dB".format(rtl) if rtl is not None else "no sample"))
    print("Wi-Fi networks: {}".format(len(wifi)))
    for row in wifi[:8]:
        print("  {:<32} {:>3}% ch {}".format(
            row["ssid"][:32], row["signal"], row["channel"]))
    print("Bluetooth devices: {}".format(len(bluetooth)))
    for line in bluetooth[:6]:
        print("  " + line)
    print("Potential nearby devices:")
    for item in candidates_seen:
        print("  - " + item)
    print("\nRefreshing every 5 seconds; Ctrl-C exits.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", help="RF-Nano serial port")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    port = args.port or nrf_port()
    connection = None
    if port:
        try:
            connection = serial.Serial(port, 9600, timeout=0.2)
            connection.write(b"HELLO\n")
        except serial.SerialException:
            connection = None
    scan = None
    try:
        while True:
            if connection:
                deadline = time.monotonic() + 4.5
                while time.monotonic() < deadline:
                    line = connection.readline()
                    if not line:
                        continue
                    try:
                        message = json.loads(line.decode("ascii"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if message.get("type") == "scan":
                        scan = message
            wifi = wifi_devices()
            bluetooth = bluetooth_devices()
            rtl = rtl_snapshot()
            draw(scan, wifi, bluetooth, rtl, candidates(wifi, bluetooth), port)
            if args.once:
                return 0
            time.sleep(5)
    except KeyboardInterrupt:
        return 0
    finally:
        if connection:
            connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
