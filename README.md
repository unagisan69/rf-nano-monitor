# Scanner Darkly

A passive, evidence-driven nearby-device observation tool for the ClockworkPi
uConsole. The first hardware backend is the existing **RF-Nano V3.0** USB
2.4 GHz channel-activity monitor and experiment logger; later backends will add
the uConsole's Wi-Fi/Bluetooth and AIO V2 radios.

![RF-Nano Lab Monitor on a uConsole](docs/screenshot.png)

## Current scope

### uConsole handoff

The GUI opens on Nearby Devices. Use `python3 monitor.py --auto-connect` to
launch it or `python3 scripts/install_desktop.py --panel --auto-connect` to pin
it to an existing wf-panel-pi panel. The terminal monitor is `monitor_mode.py`.

Continuous Wi-Fi monitoring uses a polkit-authorized TShark process and
expects the tested USB adapter on `wlan1` in monitor mode. The current adapter
guard and channel sweep are specific to the development uConsole. Continuous
capture follows one tuned channel. BLE and RTL-SDR still use short samples.
Matching PwnGrid beacons are shown as candidates. Live captures confirmed
disconnect-frame bursts, and no matching PwnGrid beacon was observed.

The next implementation priorities are portable monitor-interface selection,
continuous multi-radio collection, and validation against labeled captures.

Scanner Darkly reports observations and candidate signatures. A channel hit,
advertisement, or name match is not by itself proof of a device identity. Device
labels should carry evidence, confidence, and the raw observation used to reach
them. Active attacks, credential capture, impersonation, and disruptive
transmissions are outside the project scope.

## Features

- Live activity across **2400–2483 MHz**, with a recent-scan heatmap.
- Radio self-test before recording or packet testing is enabled.
- CSV/JSON recording with notes and manual dropout/disconnect/recovery markers.
- A bounded, addressed packet test for a second compatible NRF24 receiver.
- Independent USB hardware: no need to stop Intercept, GPSD or SDR++.
- User-local desktop launcher and optional Raspberry Pi panel integration.
- No background service or root privileges required for normal use.

### Understanding the measurements

Each channel is sampled 16 times per scan:

```text
Activity (%) = 100 × detector hits / samples
```

A hit means the NRF24L01+ received-power detector crossed its **nominal −64 dBm
threshold**. This is coarse channel activity, **not calibrated RSSI**, a spectrum
analyzer, decoded traffic or BLE packet loss. Channels are sampled sequentially;
brief signals can be missed. The app cannot identify a transmitter or distinguish
Bluetooth, Wi-Fi and proprietary signals from these readings alone.

## Hardware

- RF-Nano V3.0 with integrated NRF24L01+ and a USB data cable.
- Linux computer, including an ARM64 ClockworkPi uConsole.
- Optional: a **second RF-Nano** to verify packet-test reception.

| Radio signal | Arduino pin |
| --- | --- |
| CE | D7 |
| CSN | D8 |
| MOSI | D11 |
| MISO | D12 |
| SCK | D13 |

Older boards and clones can have different wiring. Verify the revision before
flashing. The [manufacturer's documentation](https://github.com/emakefun/rf-nano)
also describes the solder-selectable antenna routing: connecting an external
antenna alone does not necessarily select it.

### MCU compatibility

Some V3 listings advertise ATmega328PB, but the tested board's stock bootloader
reported **`1e950f` (ATmega328P)**. The working build uses MiniCore's `modelP`
variant with an external 16 MHz clock; the PB build was not reliable on that unit.
A bootloader signature does not independently establish the physical chip
marking. Verify your board and do not force a signature mismatch.

## Install the desktop app

On Debian/Raspberry Pi OS:

```sh
sudo apt update
sudo apt install git python3 python3-tk python3-serial
git clone https://github.com/unagisan69/rf-nano-monitor.git
cd rf-nano-monitor
/usr/bin/python3 scripts/install_desktop.py
```

Open **RF-Nano Lab Monitor** from the application menu, select the serial port,
and click **Connect**. The board must have the supplied firmware.

To also pin it to a Raspberry Pi `wf-panel-pi` panel:

```sh
/usr/bin/python3 scripts/install_desktop.py --panel
```

The installer backs up existing launcher/panel files and preserves other panel
entries. Log out and back in, or restart your panel, to display the icon. On
other desktops, pin the installed application using the panel's normal UI.

Run directly or connect automatically:

```sh
/usr/bin/python3 monitor.py
/usr/bin/python3 monitor.py --port /dev/ttyUSB0
/usr/bin/python3 monitor.py --auto-connect
```

CH340 devices (`1a86:7523`) are discovered automatically. Other port names can be
entered manually. Use `/dev/serial/by-id/…` when a stable path is available.
If serial access is denied, add your account to `dialout`, then log out/in:

```sh
sudo usermod -aG dialout "$USER"
```

On other Linux distributions, install Python 3, Tkinter and pyserial using your
package manager. `requirements.txt` describes the Python dependency; Tkinter is
an OS/Python-build dependency, not a PyPI package.

### AIO V2 internal USB port

The AIO V2 internal USB port is switched by **GPIO 23** and may be off after boot.
The RF-Nano will not enumerate until that power rail is enabled. On a uConsole
with this board, enable the supplied one-shot power service:

```sh
sudo install -m 644 scripts/aio-internal-usb.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now aio-internal-usb.service
/usr/bin/python3 scripts/install_desktop.py --panel --auto-connect
```

This keeps the internal port powered after boot, including when the app is
closed. The desktop app itself remains unprivileged. No firmware update is
needed when moving the RF-Nano between USB ports.

Auto-connect waits for a single matching CH340 board, then reconnects after a
USB disconnect or device-number change. If several matching devices are present,
it waits for manual selection. Clicking **Disconnect** disables automatic
reconnection for that app session. Reconnecting never resumes a recording or
starts a packet test automatically.

## Build and upload firmware

Install [Arduino CLI](https://arduino.github.io/arduino-cli/latest/installation/),
[MiniCore](https://github.com/MCUdude/MiniCore), and [RF24](https://github.com/nRF24/RF24).
Tested versions: Arduino CLI **1.6.0**, MiniCore **3.1.3**, RF24 **1.6.2**.
Application telemetry uses **9600 baud** with paced output for USB reliability.

```sh
arduino-cli core update-index \
  --additional-urls https://mcudude.github.io/MiniCore/package_MCUdude_MiniCore_index.json
arduino-cli core install MiniCore:avr@3.1.3 \
  --additional-urls https://mcudude.github.io/MiniCore/package_MCUdude_MiniCore_index.json
arduino-cli lib install 'RF24@1.6.2'

# This target matches the tested board; verify the variant for your own unit.
arduino-cli compile \
  --fqbn MiniCore:avr:328:variant=modelP,clock=16MHz_external,bootloader=uart0 \
  --output-dir build firmware/rf_nano_monitor
```

The tested board retains its factory Arduino-compatible bootloader, not
MiniCore's newer Urboot. Upload through that bootloader with:

```sh
sudo apt install avrdude
avrdude -p m328p -c arduino -P /dev/ttyUSB0 -b 115200 -D \
  -U flash:w:build/rf_nano_monitor.ino.hex:i
```

**Uploading replaces the existing sketch.** Close the app and other serial tools
first, and preserve the original sketch if possible. Do not burn a new
bootloader, change fuses, force `-F`, or disable verification to bypass errors.
Another bootloader may need different upload settings.

The original sketch on the tested unit could not be backed up reliably through
its factory bootloader. The final monitor upload **passed AVRDUDE flash
verification**, without changing bootloader or fuses. `avr_readback.py` is an
optional read-only STK500v1 diagnostic, not a guarantee that a particular
bootloader permits a complete backup.

## Record a session

1. Connect and wait for **Radio self-test PASS**.
2. Open **Session recorder**, and enter device/transport/setup notes.
3. Click **Start recording**.
4. Add timestamped **Audio dropout**, **Disconnect**, **Recovered**, or **Marker**
   observations. These buttons do not automatically detect faults.
5. Click **Stop recording**; use **Open sessions** to find the files.

Default directory: `~/Documents/RF-Nano-Sessions/<timestamp>/`.
Override with `--session-dir /path/to/sessions`.

| File | Contents |
| --- | --- |
| `scans.csv` | UTC time, elapsed seconds, sequence, sample count, 84 raw channel hit counts |
| `events.csv` | User observations, sequence gaps, errors and packet-test events |
| `session.json` | Notes, board configuration, measurement definitions and session times |

The scan CSV has 88 columns. Channel columns run from `hits_2400_mhz` through
`hits_2483_mhz`; divide by `samples_per_channel` for activity fractions.
Scans are flushed to disk individually. A detected serial disconnect ends and
saves the session; reconnect and start a new recording afterward. The reader
waits for the firmware handshake before accepting measurements after reset.

## Bounded packet test

This checks **ordinary NRF24 packet communication**, not BLE connections or
Bluetooth interference resilience.

| Setting | Fixed value |
| --- | --- |
| Batch | 10 packets, one second apart |
| Payload | 16 bytes containing `LABTEST:01` through `LABTEST:10` |
| Receiver address | `LAB01` |
| Frequency / data rate | 2440 MHz / 1 Mbps |
| Output power | Radio's minimum configured PA level |
| Auto-ACK / retries | Disabled |
| Cooldown | About 30 seconds after completion; 40 seconds between starts |

Compile `firmware/paired_receiver` with the appropriate board target and upload
to a **second** RF-Nano. Its 9600-baud serial output reports received test
messages. This is alternative firmware for another board, not something to
install alongside the monitor sketch on the same board.

Open **Packet test**, confirm that the paired receiver is ready, and click
**Send 10 test packets**. Passive scanning pauses during the batch. **Cancel
test** stops future packets; resetting returns to passive mode.

The transmitter's local result **does not confirm delivery**. If USB disappears
while the board stays powered, a batch may finish, but firmware still caps it
at ten packets. There are no arbitrary payload, channel, packet-rate,
carrier-wave or raw-register commands in the application protocol.

## Verification status

Tested on an ARM64 uConsole running Debian 13:

- Monitor firmware compiled and passed flash readback verification.
- Radio register/channel self-test and plus-variant detection passed.
- Real scans arrived with zero malformed messages after the startup handshake.
- The GUI saved six live scans, a marker and an 88-column CSV export.
- Paired-receiver firmware compiled. **Over-the-air delivery has not yet been
  verified with a second receiver.**

The app does not stop or reconfigure other radio applications. Its USB radio is
separate from AIO SDR/GPS/LoRa hardware. Only one app should open its serial port.

## Development

```sh
/usr/bin/python3 -m unittest discover -s tests -v
```

Unit tests cover measurement validation, CSV/JSON output and launcher setup.
An opt-in real-hardware/GUI check is also available:

```sh
# Requires the flashed board on /dev/ttyUSB0, a Wayland desktop and grim.
# Records passive data, takes a screenshot, then exits. No packets are transmitted.
/usr/bin/python3 tests/live_validation.py
```

This writes generated data to `~/rf-nano-monitor/validation/`, which is ignored
by Git. User recordings, board backups and local toolchains are also excluded.

| Path | Purpose |
| --- | --- |
| `monitor.py` | Tkinter app, serial reader and session recorder |
| `firmware/rf_nano_monitor/` | Monitor and bounded packet-test sketch |
| `firmware/paired_receiver/` | Companion receive-only sketch |
| `scripts/install_desktop.py` | User-local menu/panel installer |
| `tests/` | Unit tests and opt-in hardware validation |
| `avr_readback.py` | Optional read-only bootloader diagnostic |

## Troubleshooting

- **No port:** use a USB data cable, check `lsusb`, and refresh the selector.
  Multiple CH340 boards can share a generic USB ID.
- **Self-test failure:** firmware 1.0.1 retries radio initialization every two
  seconds after a failed startup check instead of remaining permanently idle.
  A passing status still requires the SPI connection and channel register test.
  Persistent failures require checking V3 CE/CSN wiring, power and the MCU build
  variant. Hello telemetry includes `init_attempts` and `uptime_ms` for diagnosis.
- **Malformed data:** use the supplied 9600-baud firmware and close competing
  serial clients. Startup fragments are ignored until a valid handshake.
- **USB detected but firmware does not respond:** the CH340 bridge enumerated,
  but the app received no compatible handshake within ten seconds. Check board
  power, cable and firmware; compare the external port if the internal connection
  is new. USB enumeration alone does not verify the AVR or radio is running.
- **Low activity:** readings depend on a coarse threshold. Check antenna routing;
  a quiet chart alone does not prove that the radio is faulty.
- **No delivery confirmation:** inspect the paired receiver's serial output;
  a local queue result is not a reception acknowledgment.

## License and acknowledgments

GPL-2.0-or-later. See [LICENSE](LICENSE).

Built using [RF24](https://github.com/nRF24/RF24),
[MiniCore](https://github.com/MCUdude/MiniCore),
[pyserial](https://github.com/pyserial/pyserial) and Python/Tkinter.
Third-party dependencies retain their own licenses and are not bundled here.
