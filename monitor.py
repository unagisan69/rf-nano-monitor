#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scanner Darkly: passive RF observation and authorized lab testing."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

import serial
from serial.tools import list_ports
from behavior import wifi_alert, ble_alert, subghz_alert, pwnagotchi_sweep, LiveWifi
from monitor_mode import wifi_devices, bluetooth_devices, rtl_snapshot

CHANNELS = 84
BG = "#11171e"
PANEL = "#19232e"
FG = "#e3edf5"
MUTED = "#9badbd"
ACCENT = "#51d6b2"


def discover_ports():
    return sorted({p.device for p in list_ports.comports()
                   if p.vid == 0x1A86 and p.pid == 0x7523})


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def validate_hello(data):
    """A missing status field is corrupt telemetry, not a failed self-test."""
    if (data.get("schema") != 1 or data.get("channels") != CHANNELS
            or type(data.get("radio_ok")) is not bool):
        raise ValueError("Incomplete or unsupported radio self-test message")


def validate_scan(data):
    """Reject malformed input rather than silently plotting invalid samples."""
    samples = data.get("samples")
    hits = data.get("hits")
    seq = data.get("seq")
    if type(samples) is not int or not 1 <= samples <= 255:
        raise ValueError("Invalid sample count")
    if type(seq) is not int or seq < 0:
        raise ValueError("Invalid scan sequence")
    if not isinstance(hits, list) or len(hits) != CHANNELS:
        raise ValueError("Expected 84 channel samples")
    if any(type(x) is not int or not 0 <= x <= samples for x in hits):
        raise ValueError("Invalid detector count")
    return samples, hits


class Recording:
    def __init__(self, root, notes, device, board):
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.path.mkdir()
        self.started = time.monotonic()
        self.metadata = {
            "started_utc": utc(), "notes": notes, "serial_port": device,
            "board": board, "channels_mhz": list(range(2400, 2484)),
            "measurement": "RPD threshold-crossing fraction, not RSSI or BLE packet loss",
            "sampling": "16 sequential observations/channel/scan; gaps between scans and during packet tests",
            "scans": 0,
        }
        self.sf = (self.path / "scans.csv").open("w", newline="")
        self.ef = (self.path / "events.csv").open("w", newline="")
        self.sw, self.ew = csv.writer(self.sf), csv.writer(self.ef)
        self.sw.writerow(["utc", "elapsed_s", "sequence", "samples_per_channel"] +
                         [f"hits_{mhz}_mhz" for mhz in range(2400, 2484)])
        self.ew.writerow(["utc", "elapsed_s", "event", "detail"])
        self.save_notes(notes)

    def save_notes(self, notes):
        self.metadata["notes"] = notes
        (self.path / "session.json").write_text(json.dumps(self.metadata, indent=2) + "\n")

    def scan(self, data):
        samples, hits = validate_scan(data)
        self.sw.writerow([utc(), round(time.monotonic() - self.started, 3), data["seq"], samples] + hits)
        self.sf.flush()
        self.metadata["scans"] += 1

    def event(self, name, detail=""):
        self.ew.writerow([utc(), round(time.monotonic() - self.started, 3), name, detail])
        self.ef.flush()

    def close(self, notes):
        self.event("recording_stopped")
        self.metadata["ended_utc"] = utc()
        self.save_notes(notes)
        self.sf.close()
        self.ef.close()


class Reader(threading.Thread):
    def __init__(self, port, messages):
        super().__init__(daemon=True)
        self.port, self.messages = port, messages
        self.stop_event = threading.Event()
        self.conn = None
        self.lock = threading.Lock()

    def emit(self, data):
        try:
            self.messages.put(data, timeout=0.3)
        except queue.Full:
            self.stop_event.set()

    def send(self, command):
        if command not in ("HELLO", "TEST10", "CANCEL"):
            raise ValueError("Unsupported board command")
        with self.lock:
            if not self.conn or not self.conn.is_open:
                raise OSError("Board is disconnected")
            self.conn.write((command + "\n").encode("ascii"))

    def run(self):
        try:
            with serial.Serial(self.port, 9600, timeout=1.5, write_timeout=1, exclusive=True) as conn:
                self.conn = conn
                self.emit({"type": "connection", "message": "USB connected; waiting for radio self-test…"})
                # Opening serial can reset the Nano; its periodic hello handles either case.
                self.send("HELLO")
                synchronized = False
                handshake_deadline = time.monotonic() + 10
                while not self.stop_event.is_set():
                    if not synchronized and time.monotonic() > handshake_deadline:
                        raise OSError("USB detected but RF-Nano firmware did not respond; check board power, cable and firmware.")
                    raw = conn.read_until(b"\n", size=1024)
                    if not raw:
                        continue
                    try:
                        data = json.loads(raw.decode("ascii"))
                        if not isinstance(data, dict):
                            continue
                        if data.get("type") == "hello":
                            validate_hello(data)
                            synchronized = True
                        if not synchronized:
                            continue
                        if data.get("type") == "scan":
                            validate_scan(data)
                        self.emit(data)
                    except (UnicodeError, ValueError):
                        # The reset transition can leave a partial old line before HELLO.
                        if synchronized:
                            self.emit({"type": "invalid", "message": "Incomplete or unrecognized serial message"})
        except (OSError, serial.SerialException) as exc:
            self.emit({"type": "error", "message": str(exc)})
        finally:
            self.conn = None
            self.emit({"type": "disconnected"})


class Monitor:
    def __init__(self, root, session_dir, auto_port=None, auto_connect=False):
        self.root, self.session_dir = root, Path(session_dir)
        self.auto_connect = auto_connect
        self.next_reconnect = 0
        self.connection_error = None
        self.messages = queue.Queue(maxsize=256)
        self.source_messages = queue.Queue(maxsize=4)
        self.reader = self.recording = None
        self.board = None
        self.last_scan = None
        self.last_sequence = None
        self.count = self.invalid = 0
        self.values = [0.0] * CHANNELS
        self.history = []
        self.test_active = False
        self.test_started = 0
        self.cooldown = 0
        self.last_folder = None
        root.title("Scanner Darkly")
        root.geometry("1040x650")
        root.minsize(760, 460)
        root.configure(bg=BG)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, font=("Sans", 10))
        style.configure("TButton", background=PANEL, padding=(10, 6))
        style.map("TButton", background=[("active", "#294354")], foreground=[("disabled", "#667483")])
        style.configure("TNotebook.Tab", padding=(12, 7))
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED)
        style.map("TNotebook.Tab", background=[("selected", "#294354"), ("active", "#243441")],
                  foreground=[("selected", FG), ("active", FG)])
        style.configure("TEntry", fieldbackground=PANEL)
        style.configure("TCombobox", fieldbackground=PANEL)
        top = ttk.Frame(root, padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, text="Scanner Darkly  /  RF monitor", font=("Sans", 17, "bold")).pack(side="left")
        ttk.Label(top, text="2.4 GHz • V3.0", foreground=ACCENT).pack(side="right")
        bar = ttk.Frame(root, padding=(14, 0, 14, 8))
        bar.pack(fill="x")
        self.port = tk.StringVar()
        self.ports = ttk.Combobox(bar, textvariable=self.port, width=36)
        self.ports.pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="left", padx=5)
        self.connect_button = ttk.Button(bar, text="Connect", command=self.toggle_connection)
        self.connect_button.pack(side="left")
        self.status = tk.StringVar(value="Connect the RF-Nano to run its radio self-test.")
        ttk.Label(root, textvariable=self.status, foreground=ACCENT, padding=(14, 0, 14, 6)).pack(fill="x")
        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=12)
        monitor, sources, sessions, packet = (ttk.Frame(notebook, padding=10) for _ in range(4))
        notebook.add(sources, text="Nearby devices")
        notebook.add(monitor, text="Channel activity")
        notebook.add(sessions, text="Session recorder")
        notebook.add(packet, text="Packet test")
        ttk.Label(monitor, text="Above-threshold activity  •  2400–2483 MHz", font=("Sans", 12, "bold")).pack(anchor="w")
        ttk.Label(monitor, text="Fraction of samples above the radio’s nominal −64 dBm detector threshold; not calibrated RSSI.",
                  foreground=MUTED, wraplength=920).pack(anchor="w", pady=(3, 5))
        self.canvas = tk.Canvas(monitor, bg=PANEL, highlightthickness=0, height=210)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<Motion>", self.hover)
        self.channel_info = tk.StringVar(value="Move over a channel to inspect it.")
        ttk.Label(monitor, textvariable=self.channel_info).pack(anchor="w", pady=4)
        self.stats = tk.StringVar(value="No samples yet")
        ttk.Label(monitor, textvariable=self.stats, foreground=MUTED).pack(anchor="w")
        self.heatmap = tk.Canvas(monitor, bg=PANEL, height=80, highlightthickness=0)
        self.heatmap.pack(fill="x", pady=(5, 0))
        ttk.Label(monitor, text="Recent scans, newest at bottom. Sampling is sequential and cannot identify devices or protocols.",
                  foreground=MUTED, wraplength=920).pack(anchor="w", pady=4)
        ttk.Label(sources, text="Passive nearby-device overview", font=("Sans", 12, "bold")).pack(anchor="w")
        ttk.Label(sources, text="Evidence comes from local interfaces only. Candidate labels are not proof of identity.",
                  foreground=MUTED, wraplength=900).pack(anchor="w", pady=(3, 10))
        self.source_status = tk.StringVar(value="Sampling behavior alerts and radio activity…")
        ttk.Label(sources, textvariable=self.source_status, foreground=ACCENT, wraplength=900).pack(anchor="w")
        self.source_progress = ttk.Progressbar(sources, mode="indeterminate", length=140)
        self.source_progress.pack(anchor="w", pady=4)
        self.source_nrf = tk.StringVar(value="nRF24: waiting for telemetry")
        ttk.Label(sources, textvariable=self.source_nrf).pack(anchor="w")
        self.ble_access_status = tk.StringVar(value="")
        self.ble_access_result = queue.Queue()
        self.live_wifi = None
        self.live_wifi_status = tk.StringVar(value="Continuous Wi-Fi capture stopped")
        self.live_wifi_button = ttk.Button(sources, text="Start continuous Wi-Fi monitoring",
                                            command=self.toggle_live_wifi)
        self.live_wifi_button.pack(anchor="w", pady=4)
        ttk.Label(sources, textvariable=self.live_wifi_status, wraplength=850).pack(anchor="w")
        self.ble_access_button = ttk.Button(sources, text="Authorize 6-second BLE sample",
                                           command=self.authorize_ble)
        self.ble_access_button.pack(anchor="w", pady=4)
        self.wifi_access_button = ttk.Button(sources, text="Authorize 4-second Wi-Fi sample",
                                            command=lambda: self.authorize_ble(wifi_alert))
        self.wifi_access_button.pack(anchor="w", pady=4)
        self.sweep_button = ttk.Button(sources, text="Sweep for Pwnagotchi beacons",
                                       command=lambda: self.authorize_ble(pwnagotchi_sweep))
        self.sweep_button.pack(anchor="w", pady=4)
        ttk.Label(sources, textvariable=self.ble_access_status, wraplength=850).pack(anchor="w")
        self.source_text = tk.Text(sources, height=20, bg=PANEL, fg=FG, insertbackground=FG,
                                   wrap="word", relief="flat", state="disabled")
        self.source_text.pack(fill="both", expand=True, pady=(8, 0))
        ttk.Label(sessions, text="Record measurements and observations", font=("Sans", 12, "bold")).pack(anchor="w")
        ttk.Label(sessions, text="Device, transport, setup and test notes:").pack(anchor="w", pady=(12, 4))
        self.notes = tk.Text(sessions, height=4, bg=PANEL, fg=FG, insertbackground=FG, wrap="word", relief="flat")
        self.notes.pack(fill="x")
        controls = ttk.Frame(sessions)
        controls.pack(fill="x", pady=10)
        self.record_button = ttk.Button(controls, text="Start recording", command=self.toggle_recording)
        self.record_button.pack(side="left")
        ttk.Button(controls, text="Save notes", command=self.save_notes).pack(side="left", padx=8)
        ttk.Button(controls, text="Open sessions", command=self.open_sessions).pack(side="left")
        markers = ttk.Frame(sessions)
        markers.pack(fill="x", pady=6)
        for name in ("Audio dropout", "Disconnect", "Recovered", "Marker"):
            ttk.Button(markers, text=name, command=lambda n=name: self.mark(n)).pack(side="left", padx=(0, 6))
        self.record_status = tk.StringVar(value="Each session saves scans.csv, events.csv and session.json.")
        ttk.Label(sessions, textvariable=self.record_status, wraplength=900, foreground=ACCENT).pack(anchor="w", pady=10)
        ttk.Label(sessions, text="Detector counts are recorded as raw hits plus sample counts.\n"
                  "Occupancy (%) = 100 × hits / samples. User markers are observations, not automatic BLE measurements.",
                  foreground=MUTED, wraplength=900).pack(anchor="w", pady=8)
        ttk.Label(packet, text="Addressed NRF24 packet check", font=("Sans", 12, "bold")).pack(anchor="w")
        ttk.Label(packet, text="Sends 10 short LABTEST packets, one per second, at minimum configured power.\n"
                  "Fixed receiver address LAB01 • 2440 MHz • 1 Mbps • no acknowledgments or retries.\n"
                  "Monitoring pauses during the test. A 30-second cooldown follows.", wraplength=900).pack(anchor="w", pady=12)
        ttk.Label(packet, text="A second NRF24 board running the supplied paired_receiver sketch is needed to verify receipt.\n"
                  "This is not a Bluetooth test transmitter, and it does not measure delivery or interference resilience by itself.",
                  foreground=MUTED, wraplength=900).pack(anchor="w", pady=8)
        self.confirm = tk.BooleanVar(value=False)
        ttk.Checkbutton(packet, text="My paired NRF24 receiver is ready on LAB01 / 2440 MHz", variable=self.confirm).pack(anchor="w", pady=8)
        line = ttk.Frame(packet)
        line.pack(fill="x", pady=10)
        self.tx_button = ttk.Button(line, text="Send 10 test packets", command=self.start_test)
        self.tx_button.pack(side="left")
        ttk.Button(line, text="Cancel test", command=lambda: self.send("CANCEL")).pack(side="left", padx=8)
        self.tx_status = tk.StringVar(value="Idle — passive monitoring is the default.")
        ttk.Label(packet, textvariable=self.tx_status, foreground=ACCENT, wraplength=900).pack(anchor="w", pady=8)
        ttk.Label(root, text="RF-Nano uses its own USB radio; Intercept, GPS and SDR++ can stay independent.",
                  foreground=MUTED, padding=(14, 8)).pack(fill="x")
        self.refresh()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)
        root.after(1200, self.refresh_sources)
        if auto_port:
            self.port.set(auto_port)
            root.after(300, self.toggle_connection)

    def refresh(self):
        ports = discover_ports()
        self.ports["values"] = ports
        if len(ports) == 1 and not self.reader and not Path(self.port.get() or '/nonexistent').exists():
            self.port.set(ports[0])

    def try_auto_connect(self):
        if not self.auto_connect or self.reader or time.monotonic() < self.next_reconnect:
            return
        self.next_reconnect = time.monotonic() + 3
        ports = discover_ports()
        self.ports["values"] = ports
        if len(ports) != 1:
            self.status.set("Waiting for RF-Nano USB device…" if not ports else
                            "Multiple CH340 devices found — select the RF-Nano and click Connect.")
            return
        self.port.set(ports[0])
        self.toggle_connection(automatic=True)

    def toggle_connection(self, automatic=False):
        if not automatic:
            self.auto_connect = False
        if self.reader:
            self.disconnect()
            return
        if not self.port.get():
            messagebox.showinfo("RF-Nano", "Select or enter the RF-Nano serial port.")
            return
        self.messages = queue.Queue(maxsize=256)
        self.connection_error = None
        self.board = None
        self.last_scan = self.last_sequence = None
        self.test_active = False
        self.reader = Reader(self.port.get(), self.messages)
        self.reader.start()
        self.connect_button["text"] = "Disconnect"

    def disconnect(self):
        if self.reader:
            if self.test_active:
                try:
                    self.reader.send("CANCEL")
                except OSError:
                    pass
            self.reader.stop_event.set()
            self.reader.join(timeout=1.5)
        self.reader = None
        self.test_active = False
        self.board = None
        self.connect_button["text"] = "Connect"
        self.status.set("Disconnected")
        if self.recording:
            self.recording.event("serial_disconnected")
            self.stop_recording()

    def send(self, command):
        try:
            if not self.reader:
                raise OSError("Connect the board first")
            self.reader.send(command)
        except (OSError, serial.SerialException) as exc:
            self.status.set(str(exc))

    def start_test(self):
        if not self.board or not self.board.get("radio_ok"):
            messagebox.showinfo("Packet test", "Connect a board with a passing radio self-test first.")
            return
        if self.test_active or time.monotonic() < self.cooldown:
            return
        if not self.confirm.get():
            messagebox.showinfo("Packet test", "Confirm that your paired NRF24 receiver is ready.")
            return
        self.send("TEST10")

    def note_text(self):
        return self.notes.get("1.0", "end").strip()

    def toggle_recording(self):
        if self.recording:
            self.stop_recording()
            return
        if not self.board or not self.board.get("radio_ok"):
            messagebox.showinfo("Recorder", "Connect a board with a passing self-test first.")
            return
        try:
            self.recording = Recording(self.session_dir, self.note_text(), self.port.get(), self.board)
            self.last_folder = self.recording.path
            self.record_status.set(f"Recording → {self.recording.path}")
            self.record_button["text"] = "Stop recording"
        except OSError as exc:
            messagebox.showerror("Recorder", str(exc))

    def stop_recording(self):
        if self.recording:
            self.recording.close(self.note_text())
            self.record_status.set(f"Saved → {self.recording.path}")
            self.recording = None
            self.record_button["text"] = "Start recording"

    def save_notes(self):
        if self.recording:
            self.recording.save_notes(self.note_text())

    def mark(self, name):
        if not self.recording:
            messagebox.showinfo("Recorder", "Start a recording before adding markers.")
            return
        self.recording.event(name, self.note_text())
        self.record_status.set(f"Marked {name} → {self.recording.path.name}")

    def open_sessions(self):
        self.session_dir.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(self.session_dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def refresh_sources(self):
        self.source_status.set("Sampling Wi-Fi, Bluetooth and sub-GHz activity…")
        self.source_progress.start(80)
        def collect():
            try:
                wifi = wifi_devices()
                bt = bluetooth_devices()
                peak = rtl_snapshot()
                alerts = [wifi_alert(), ble_alert(), subghz_alert()]
                self.source_messages.put((wifi, bt, peak, alerts))
            except OSError as exc:
                self.source_messages.put(([], [], None, [str(exc)]))
        threading.Thread(target=collect, daemon=True).start()

    def authorize_ble(self, capture=ble_alert):
        if not self.live_wifi:
            self.live_wifi_button.state(["disabled"])
        self.ble_access_button.state(["disabled"])
        self.wifi_access_button.state(["disabled"])
        self.sweep_button.state(["disabled"])
        self.ble_access_status.set("Waiting for authorization and sampling radio traffic…")

        def collect():
            try:
                self.ble_access_result.put(capture(elevated=True))
            except OSError as exc:
                self.ble_access_result.put(str(exc))

        threading.Thread(target=collect, daemon=True).start()
        self.root.after(200, self.poll_ble_access)

    def toggle_live_wifi(self):
        if self.live_wifi:
            self.live_wifi.stop()
            self.live_wifi_button.state(["disabled"])
            return
        try:
            self.live_wifi = LiveWifi()
        except OSError as exc:
            self.live_wifi_status.set(str(exc))
            return
        self.sweep_button.state(["disabled"])
        self.live_wifi_button.configure(text="Stop continuous Wi-Fi monitoring")
        threading.Thread(target=self.live_wifi.read, daemon=True).start()
        self.poll_live_wifi()

    def poll_live_wifi(self):
        self.live_wifi_status.set(self.live_wifi.status())
        if self.live_wifi.process.poll() is None:
            self.root.after(500, self.poll_live_wifi)
            return
        self.live_wifi.stop()
        self.live_wifi = None
        self.live_wifi_button.configure(text="Start continuous Wi-Fi monitoring")
        self.live_wifi_button.state(["!disabled"])
        self.sweep_button.state(["!disabled"])

    def poll_ble_access(self):
        try:
            result = self.ble_access_result.get_nowait()
        except queue.Empty:
            self.root.after(200, self.poll_ble_access)
            return
        self.ble_access_status.set(result)
        self.ble_access_button.state(["!disabled"])
        self.wifi_access_button.state(["!disabled"])
        if not self.live_wifi:
            self.sweep_button.state(["!disabled"])
            self.live_wifi_button.state(["!disabled"])

    def render_sources(self, wifi, bt, peak, alerts):
        lines = ["Behavior samples", *alerts, "",
                 "nRF24: live activity is shown on the Channel activity tab.",
                 "RTL-SDR (433 MHz): {}".format("peak {:.1f} dB".format(peak) if peak is not None else "no sample"),
                 "", "Wi-Fi:"]
        for row in wifi[:12]:
            lines.append("  {ssid} — {signal}% — channel {channel}".format(**row))
        lines.append("\nBluetooth (known devices):")
        lines.extend("  " + line for line in bt[:12])
        combined = " ".join([row["ssid"] for row in wifi] + bt).lower()
        candidates = []
        if "pwnagotchi" in combined:
            candidates.append("Pwnagotchi candidate")
        if "flipper" in combined:
            candidates.append("Flipper Zero candidate")
        if "m5" in combined or "m5stack" in combined:
            candidates.append("M5Stack candidate")
        lines.append("\nPotential devices:")
        lines.extend("  - " + item for item in (candidates or ["No known candidate signature observed"]))
        self.source_text.configure(state="normal")
        self.source_text.delete("1.0", "end")
        self.source_text.insert("1.0", "\n".join(lines))
        self.source_text.configure(state="disabled")
        self.source_progress.stop()
        self.source_status.set(f"Last sample finished at {datetime.now():%H:%M:%S} · repeating automatically")

    def poll(self):
        try:
            try:
                self.render_sources(*self.source_messages.get_nowait())
                self.root.after(1000, self.refresh_sources)
            except queue.Empty:
                pass
            for _ in range(100):
                data = self.messages.get_nowait()
                kind = data.get("type")
                if kind == "hello":
                    if data.get("schema") != 1 or data.get("channels") != CHANNELS:
                        self.status.set("Unsupported board firmware — install the supplied sketch.")
                        self.board = None
                    else:
                        self.board = data
                        if not self.test_active:
                            self.status.set("Radio self-test PASS • passive monitoring" if data.get("radio_ok") else
                                            "Radio self-test failed • firmware retrying initialization; check board power")
                elif kind == "scan":
                    samples, hits = validate_scan(data)
                    if not self.board or not self.board.get("radio_ok"):
                        continue
                    if self.last_sequence is not None and data["seq"] != (self.last_sequence + 1) % (2 ** 32):
                        if self.recording:
                            self.recording.event("sequence_gap", f"{self.last_sequence} → {data['seq']}")
                    self.last_sequence = data["seq"]
                    self.last_scan = time.monotonic()
                    self.count += 1
                    self.values = [x * 100 / samples for x in hits]
                    self.history.append(self.values[:])
                    self.history = self.history[-40:]
                    if self.recording:
                        self.recording.scan(data)
                    self.draw()
                elif kind == "test_start":
                    self.test_active = True
                    self.test_started = time.monotonic()
                    self.cooldown = self.test_started + 40
                    self.status.set("Bounded packet test • passive scans paused")
                    self.tx_status.set("Packet test started — 0 / 10")
                elif kind == "tx":
                    self.tx_status.set(f"Packet {data.get('packet')} / 10 • queued: {data.get('queued')} • receipt unverified")
                elif kind == "test_end":
                    self.test_active = False
                    self.tx_status.set(f"Test {data.get('reason')} • passive monitoring resumed; receipt requires second receiver")
                elif kind == "invalid":
                    self.invalid += 1
                elif kind in ("error", "connection"):
                    self.status.set(data.get("message", kind))
                    if kind == "error":
                        self.connection_error = data.get("message", kind)
                elif kind == "disconnected":
                    self.disconnect()
                    self.next_reconnect = time.monotonic() + 3
                    if self.connection_error:
                        self.status.set(self.connection_error)
                if self.recording and kind in ("test_start", "tx", "test_end", "error", "hello"):
                    self.recording.event(kind, json.dumps(data, separators=(",", ":")))
        except queue.Empty:
            pass
        except (OSError, ValueError) as exc:
            self.status.set(f"Recording/input error: {exc}")
            if self.recording:
                self.stop_recording()
        if self.test_active and time.monotonic() - self.test_started > 15:
            self.test_active = False
            self.status.set("Packet test status timed out; reconnect to verify board state.")
        if self.last_scan:
            age = time.monotonic() - self.last_scan
            if hasattr(self, "source_nrf"):
                self.source_nrf.set(
                    f"nRF24: {sum(value > 0 for value in self.values)}/{CHANNELS} active channels"
                    f" · peak {max(self.values):.0f}% · sample {age:.1f}s ago"
                    if self.reader and age <= 8 else "nRF24: no recent telemetry")
            self.stats.set(f"{self.count} scans • 16 samples/channel • latest {age:.1f}s ago • invalid messages: {self.invalid}")
            if age > 8 and not self.test_active and self.reader:
                self.status.set("No recent scans — check USB connection and firmware.")
        elif hasattr(self, "source_nrf"):
            self.source_nrf.set("nRF24: waiting for telemetry")
        ready = bool(self.board and self.board.get("radio_ok") and not self.test_active and time.monotonic() >= self.cooldown)
        self.tx_button["state"] = "normal" if ready else "disabled"
        self.try_auto_connect()
        self.root.after(100, self.poll)

    def draw(self):
        c = self.canvas
        c.delete("all")
        w, h = max(c.winfo_width(), 100), max(c.winfo_height(), 100)
        left, right, top, bottom = 36, w - 12, 12, h - 27
        span = (right - left) / CHANNELS
        for pct in (0, 25, 50, 75, 100):
            y = bottom - (bottom - top) * pct / 100
            c.create_line(left, y, right, y, fill="#2b3947")
            c.create_text(left - 5, y, text=str(pct), fill=MUTED, anchor="e", font=("Sans", 8))
        for i, value in enumerate(self.values):
            x = left + i * span
            c.create_rectangle(x + 1, bottom - (bottom - top) * value / 100, x + span, bottom,
                               fill=ACCENT if value < 50 else "#f4b55f", outline="")
        for i in (0, 10, 20, 30, 40, 50, 60, 70, 83):
            c.create_text(left + (i + .5) * span, bottom + 15, text=str(2400 + i), fill=MUTED, font=("Sans", 8))
        hm = self.heatmap
        hm.delete("all")
        hw, hh = max(hm.winfo_width(), 100), max(hm.winfo_height(), 40)
        for row, values in enumerate(self.history):
            y = hh - (len(self.history) - row) * hh / 40
            for i, v in enumerate(values):
                t = v / 100
                color = f"#{int(25+56*t):02x}{int(35+179*t):02x}{int(46+132*t):02x}"
                hm.create_rectangle(i*hw/CHANNELS, y, (i+1)*hw/CHANNELS+1, y+hh/40+1, fill=color, outline="")

    def hover(self, event):
        span = (self.canvas.winfo_width() - 48) / CHANNELS
        if span <= 0:
            return
        i = min(CHANNELS - 1, max(0, int((event.x - 36) / span)))
        self.channel_info.set(f"{2400+i} MHz  •  {self.values[i]:.1f}% above-threshold observations")

    def close(self):
        if self.live_wifi:
            self.live_wifi.stop()
        self.auto_connect = False
        self.disconnect()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    connection = parser.add_mutually_exclusive_group()
    connection.add_argument("--port", help="Connect to this serial port at startup")
    connection.add_argument("--auto-connect", action="store_true",
                            help="Discover one CH340 board and reconnect after USB changes")
    parser.add_argument("--session-dir", type=Path, default=Path.home()/"Documents/RF-Nano-Sessions")
    args = parser.parse_args()
    root = tk.Tk()
    Monitor(root, args.session_dir, args.port, args.auto_connect)
    root.mainloop()


if __name__ == "__main__":
    main()
