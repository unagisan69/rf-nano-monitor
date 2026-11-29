# SPDX-License-Identifier: GPL-2.0-or-later
"""Opt-in GUI + real-hardware recorder check; does not transmit test packets."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor import Monitor

base = Path.home() / 'rf-nano-monitor/validation'
base.mkdir(parents=True, exist_ok=True)
root = tk.Tk()
app = Monitor(root, base / 'sessions', '/dev/ttyUSB0')
deadline = time.monotonic() + 45
failure = []


def check():
    try:
        if time.monotonic() > deadline:
            raise RuntimeError('Timed out waiting for healthy radio and recorded scans')
        if app.board and app.board.get('radio_ok') and app.recording is None and app.last_folder is None:
            app.notes.insert('1.0', 'Installation validation: real passive channel measurements; no packet test sent.')
            app.toggle_recording()
        if app.recording and app.recording.metadata['scans'] >= 6:
            app.mark('Validation marker')
            app.stop_recording()
            with (app.last_folder / 'scans.csv').open() as f:
                scans = list(csv.DictReader(f))
            with (app.last_folder / 'events.csv').open() as f:
                events = list(csv.DictReader(f))
            assert len(scans) >= 6, 'Insufficient recorded scans'
            assert all(len(row) == 88 and row['samples_per_channel'] == '16' for row in scans), 'Invalid CSV structure'
            assert any(row['event'] == 'Validation marker' for row in events), 'Marker not saved'
            assert app.invalid == 0, f'{app.invalid} malformed serial messages after handshake'
            result = {'radio': app.board, 'recorded_scans': len(scans), 'invalid_messages': app.invalid,
                      'csv_columns': 88, 'marker_saved': True, 'session': str(app.last_folder),
                      'transmit_test_run': False}
            (base / 'results.json').write_text(json.dumps(result, indent=2) + '\n')
            root.update_idletasks()
            subprocess.run(['grim', str(base / 'monitor.png')], check=True)
            print(json.dumps(result), flush=True)
            app.close()
            return
    except Exception as exc:
        failure.append(str(exc))
        print('VALIDATION FAILED:', exc, flush=True)
        app.close()
        return
    root.after(200, check)


root.after(300, check)
root.mainloop()
if failure:
    raise SystemExit(1)
