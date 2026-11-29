# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from install_desktop import install


class LauncherTests(unittest.TestCase):
    def setup_project(self, root):
        project = root / 'project with spaces %'
        project.mkdir()
        (project / 'monitor.py').write_text('# fixture\n')
        (project / 'icon.svg').write_text('<svg/>\n')
        return project

    def test_launcher_quotes_checkout_path_and_port(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = self.setup_project(root)
            launcher = install(project, root / 'home', port='/dev/example port')
            content = launcher.read_text()
            self.assertIn('project with spaces %%/monitor.py"', content)
            self.assertIn('--port "/dev/example port"', content)
            self.assertIn('Terminal=false', content)

    def test_panel_preserves_existing_entries_and_original_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = self.setup_project(root)
            home = root / 'home'
            panel = home / '.config/wf-panel-pi/wf-panel-pi.ini'
            panel.parent.mkdir(parents=True)
            original = '[panel]\nposition=bottom\nlaunchers=browser intercept\n[dock]\nlaunchers=separate\n'
            panel.write_text(original)
            install(project, home, panel=True)
            install(project, home, panel=True)
            content = panel.read_text()
            self.assertEqual(content.count('rf-nano-monitor'), 1)
            self.assertIn('launchers=browser intercept rf-nano-monitor', content)
            self.assertIn('[dock]\nlaunchers=separate', content)
            self.assertEqual(Path(str(panel) + '.before-rf-nano-monitor').read_text(), original)

    def test_missing_panel_gives_clear_error(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = self.setup_project(root)
            with self.assertRaisesRegex(ValueError, 'No wf-panel-pi'):
                install(project, root / 'home', panel=True)

    def test_auto_discovery_launcher_has_no_fixed_usb_path(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = self.setup_project(root)
            launcher = install(project, root / 'home', auto_connect=True)
            self.assertIn(' --auto-connect', launcher.read_text())
            self.assertNotIn('/dev/ttyUSB', launcher.read_text())


if __name__ == '__main__':
    unittest.main()
