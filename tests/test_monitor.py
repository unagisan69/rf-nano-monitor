# SPDX-License-Identifier: GPL-2.0-or-later
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor import Recording, validate_scan, validate_hello


class DataContractTests(unittest.TestCase):
    def test_self_test_requires_explicit_boolean_status(self):
        for status in (True, False):
            validate_hello({"schema": 1, "channels": 84, "radio_ok": status})
        for fields in ({}, {"radio_ok": None}, {"radio_ok": 0}, {"radio_ok": "false"},
                       {"radio_ok": True, "channels": 83}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate_hello({"schema": 1, "channels": 84, **fields})

    def test_accepts_zero_and_full_occupancy(self):
        data = {"seq": 1, "samples": 16, "hits": [0, 16] * 42}
        samples, hits = validate_scan(data)
        self.assertEqual(samples, 16)
        self.assertEqual(sum(hits), 672)

    def test_rejects_incomplete_or_impossible_measurements(self):
        for change in ({"hits": [0] * 83}, {"hits": [17] * 84},
                       {"samples": 0}, {"seq": -1}, {"hits": [True] * 84}):
            data = {"seq": 0, "samples": 16, "hits": [0] * 84, **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_scan(data)

    def test_csv_and_notes_survive_recording_close(self):
        with tempfile.TemporaryDirectory() as folder:
            recorder = Recording(folder, "Initial setup", "/dev/example", {"radio_ok": True})
            recorder.scan({"seq": 7, "samples": 16, "hits": list(range(17)) * 4 + [0] * 16})
            recorder.event("Audio dropout", "A comma, and a newline\nare valid notes")
            recorder.close("Finished setup")
            with (recorder.path / "scans.csv").open() as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["hits_2416_mhz"], "16")
            self.assertEqual(rows[0]["hits_2483_mhz"], "0")
            with (recorder.path / "events.csv").open() as f:
                events = list(csv.DictReader(f))
            self.assertEqual(events[0]["detail"], "A comma, and a newline\nare valid notes")
            metadata = json.loads((recorder.path / "session.json").read_text())
            self.assertEqual(metadata["scans"], 1)
            self.assertEqual(metadata["notes"], "Finished setup")
            self.assertIn("ended_utc", metadata)


if __name__ == "__main__":
    unittest.main()
