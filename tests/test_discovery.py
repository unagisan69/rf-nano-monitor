# SPDX-License-Identifier: GPL-2.0-or-later
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
import queue

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor import Monitor, Reader


class AutoConnectionTests(TestCase):
    def app(self):
        app = object.__new__(Monitor)
        app.auto_connect = True
        app.reader = None
        app.next_reconnect = 0
        app.ports = {}
        app.port = Mock()
        app.status = Mock()
        app.toggle_connection = Mock()
        return app

    def test_waits_for_internal_port_to_enumerate(self):
        app = self.app()
        with patch('monitor.discover_ports', return_value=[]):
            app.try_auto_connect()
        app.toggle_connection.assert_not_called()
        self.assertIn('Waiting', app.status.set.call_args.args[0])

    def test_selects_current_device_number(self):
        app = self.app()
        with patch('monitor.discover_ports', return_value=['/dev/ttyUSB2']):
            app.try_auto_connect()
        app.port.set.assert_called_once_with('/dev/ttyUSB2')
        app.toggle_connection.assert_called_once_with(automatic=True)

    def test_multiple_adapters_require_manual_selection(self):
        app = self.app()
        with patch('monitor.discover_ports', return_value=['/dev/ttyUSB0', '/dev/ttyUSB1']):
            app.try_auto_connect()
        app.toggle_connection.assert_not_called()
        self.assertIn('Multiple', app.status.set.call_args.args[0])

    def test_manual_disconnect_stays_disconnected(self):
        app = self.app()
        app.auto_connect = False
        with patch('monitor.discover_ports', return_value=['/dev/ttyUSB0']):
            app.try_auto_connect()
        app.toggle_connection.assert_not_called()

    def test_silent_usb_bridge_reports_handshake_failure(self):
        messages = queue.Queue()
        reader = Reader('/dev/example', messages)
        with patch('monitor.serial.Serial'), patch('monitor.time.monotonic', side_effect=[0, 11]):
            reader.run()
        events = list(messages.queue)
        self.assertEqual([event['type'] for event in events], ['connection', 'error', 'disconnected'])
        self.assertIn('firmware did not respond', events[1]['message'])
