"""Bounded, receive-only sampling for the behavior alerts view."""
import csv
from collections import deque
from pathlib import Path
import shutil
import subprocess
import time


WIFI_FILTER = (
    "wlan.fc.type_subtype == 0x0c || wlan.fc.type_subtype == 0x0a || "
    "(wlan.fc.type_subtype == 0x08 && wlan.sa == de:ad:be:ef:de:ad)"
)


class LiveWifi:
    def __init__(self):
        script = r'''
test "$(cat /sys/class/net/wlan1/address)" = 74:19:f8:16:d5:64 &&
test "$(cat /sys/class/net/wlan1/type)" = 803 ||
    { echo "USB monitor interface wlan1 unavailable" >&2; exit 1; }
exec 3<&0
/usr/bin/tshark -n -l -i wlan1 -Y "$1" -T fields -e wlan.fc.type_subtype &
capture=$!
( IFS= read -r stop <&3 || true; kill "$capture" 2>/dev/null || true ) &
watchdog=$!
wait "$capture"
result=$?
kill "$watchdog" 2>/dev/null || true
exit "$result"
'''
        self.process = subprocess.Popen(
            ["pkexec", "--disable-internal-agent", "/bin/sh", "-c", script,
             "scanner-darkly", WIFI_FILTER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace")
        self.started = None
        self.last_beacon = None
        self.beacons = 0
        self.disconnects = deque(maxlen=4096)
        self.detail = "Waiting for desktop authorization and capture startup…"

    def read(self):
        for line in self.process.stdout:
            value = line.strip()
            now = time.monotonic()
            if value.startswith("Capturing on"):
                self.started = now
            elif value in {"0x000c", "0x000a", "0x0c", "0x0a", "12", "10"}:
                self.disconnects.append(now)
            elif value in {"0x0008", "0x08", "8"}:
                self.beacons += 1
                self.last_beacon = now
            elif value:
                self.detail = value

    def stop(self):
        self.process.stdin.close()

    def status(self):
        code = self.process.poll()
        if code is not None:
            return f"Wi-Fi capture ended ({code}) · {self.detail}"
        if self.started is None:
            return self.detail
        now = time.monotonic()
        count = sum(now - event <= 4 for event in self.disconnects.copy())
        burst = " · disconnect burst" if count >= 8 else ""
        peer = (f"Pwnagotchi candidate: {self.beacons} beacon(s), last {now - self.last_beacon:.0f}s ago"
                if self.last_beacon is not None else "Pwnagotchi: awaiting matching beacons")
        return f"Wi-Fi live on wlan1 · {now - self.started:.0f}s · {count} disconnect frames/4s{burst}\n{peer}"


def sample(command, seconds=6, accept_timeout=False):
    if not shutil.which(command[0]):
        return "", f"{command[0]} is unavailable"
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                errors="replace", timeout=seconds)
    except subprocess.TimeoutExpired as exc:
        return (exc.stdout or b"").decode(errors="replace"), None
    if result.returncode and not (accept_timeout and result.returncode == 124):
        lines = result.stderr.strip().splitlines()
        return "", lines[-1] if lines else f"{command[0]} exited {result.returncode}"
    return result.stdout, None


def wifi_alert(elevated=False):
    interfaces = []
    for path in Path("/sys/class/net").glob("*/type"):
        try:
            if path.read_text().strip() == "803":
                interfaces.append(path.parent.name)
        except OSError:
            continue
    if not interfaces:
        return "Wi-Fi: unavailable · requires an existing monitor-mode interface"
    interface = sorted(interfaces)[0]
    command = ["tshark", "-n", "-l", "-i", interface, "-a", "duration:4",
                            "-Y", WIFI_FILTER,
                            "-T", "fields", "-e", "wlan.fc.type_subtype"]
    if elevated:
        command = ["pkexec", "--disable-internal-agent", "/usr/bin/tshark", *command[1:]]
    output, error = sample(command, seconds=60 if elevated else 6)
    if error:
        return f"Wi-Fi ({interface}): {error}"
    count = sum(line.strip() in {"0x000c", "0x000a", "0x0c", "0x0a", "12", "10"}
                for line in output.splitlines())
    alert = " · disconnect burst" if count >= 8 else ""
    beacons = sum(line.strip() in {"0x0008", "0x08", "8"} for line in output.splitlines())
    peer = (f"Pwnagotchi candidate: {beacons} matching beacon(s)"
            if beacons else "Pwnagotchi: no matching beacons in this sample")
    return f"Wi-Fi ({interface}): {count} disconnect frames in 4 s{alert}\n{peer}"


def pwnagotchi_sweep(elevated=False):
    """Sweep only the dedicated USB radio and restore its previous channel."""
    script = r'''
set -eu
test "$(cat /sys/class/net/wlan1/address)" = 74:19:f8:16:d5:64
test "$(cat /sys/class/net/wlan1/type)" = 803
original=$(/usr/sbin/iw dev wlan1 info | awk '$1 == "channel" {print $2; exit}')
test -n "$original"
trap '/usr/sbin/iw dev wlan1 set channel "$original"' EXIT
trap 'exit 1' HUP INT TERM
for ch in 1 6 11 2 3 4 5 7 8 9 10; do
    /usr/sbin/iw dev wlan1 set channel "$ch" || continue
    hits=$(/usr/bin/tshark -n -i wlan1 -a duration:2 \
        -Y 'wlan.fc.type_subtype == 0x08 && wlan.sa == de:ad:be:ef:de:ad' \
        -T fields -e wlan.sa) || continue
    printf 'checked %s\n' "$ch"
    if [ -n "$hits" ]; then
        printf 'matched %s\n' "$ch"
    fi
done
'''
    if not elevated:
        return "Pwnagotchi sweep requires desktop authorization"
    output, error = sample(["pkexec", "--disable-internal-agent", "/bin/sh", "-c", script],
                           seconds=120)
    if error:
        return f"Pwnagotchi sweep: {error}"
    checked = [line.split()[1] for line in output.splitlines() if line.startswith("checked ")]
    matches = [line.split()[1] for line in output.splitlines() if line.startswith("matched ")]
    if matches:
        return "Pwnagotchi candidate · matching beacons on channel(s) " + ", ".join(matches)
    if checked:
        return "Pwnagotchi: no matching beacons on sampled channels " + ", ".join(checked)
    return "Pwnagotchi sweep: no channels sampled · check the USB adapter and capture permissions"


def ble_alert(elevated=False):
    if elevated:
        output, error = sample(
            ["pkexec", "--disable-internal-agent", "/usr/bin/timeout", "6s",
             "/usr/bin/stdbuf", "-oL", "/usr/bin/btmon"],
            seconds=60, accept_timeout=True)
    else:
        output, error = sample(["stdbuf", "-oL", "btmon"])
    if error:
        return f"BLE: {error}"
    advertisement = False
    count = 0
    for line in output.splitlines():
        if line.startswith((">", "<", "@", "=")):
            advertisement = False
        elif "Advertising Report (0x" in line:
            advertisement = True
        elif advertisement and line.lstrip().startswith("Event type:"):
            count += 1
    if not count:
        return "BLE: no HCI reports sampled · requires ongoing BLE discovery"
    alert = " · high report rate" if count >= 60 else ""
    return f"BLE: {count} advertising reports in 6 s{alert}"


def subghz_alert():
    output, error = sample(["rtl_power", "-f", "433M:434M:250k", "-g", "0",
                            "-i", "1", "-e", "5s", "-"], seconds=8)
    if error:
        return f"Sub-GHz: {error}"
    active = []
    for row in csv.reader(output.splitlines()):
        try:
            bins = [float(value) for value in row[6:]]
        except ValueError:
            continue
        if len(bins) > 1:
            active.append(max(bins) - min(bins) >= 12)
    if not active:
        return "Sub-GHz: no usable 433–434 MHz snapshots"
    transitions = sum(on and not previous for previous, on in zip([False] + active, active))
    alert = " · repeated narrowband activity" if transitions >= 2 else ""
    return f"Sub-GHz (433–434 MHz): {sum(active)}/{len(active)} elevated snapshots{alert}"
