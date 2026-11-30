#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Install user-local application and optional wf-panel-pi launchers."""
import argparse
from pathlib import Path
import shutil


def desktop_arg(value):
    value = str(value).replace('%', '%%')
    for char in ('\\', '"', '`', '$'):
        value = value.replace(char, '\\' + char)
    return '"' + value + '"'


def preserve(path):
    backup = Path(str(path) + '.before-scanner-darkly')
    if path.exists() and not backup.exists():
        shutil.copy2(path, backup)


def install(project, home, panel=False, port=None, auto_connect=False):
    project, home = Path(project).resolve(), Path(home)
    if not (project / 'monitor.py').is_file() or not (project / 'icon.svg').is_file():
        raise ValueError('Run the installer from a complete project checkout')
    panel_file = home / '.config/wf-panel-pi/wf-panel-pi.ini'
    if panel and not panel_file.is_file():
        raise ValueError('No wf-panel-pi configuration found; install without --panel and pin through your desktop UI')
    launcher = home / '.local/share/applications/scanner-darkly.desktop'
    launcher.parent.mkdir(parents=True, exist_ok=True)
    preserve(launcher)
    command = '/usr/bin/python3 ' + desktop_arg(project / 'monitor.py')
    if port:
        command += ' --port ' + desktop_arg(port)
    elif auto_connect:
        command += ' --auto-connect'
    launcher.write_text('\n'.join([
        '[Desktop Entry]', 'Type=Application', 'Name=Scanner Darkly',
        'Comment=Passive nearby-device and RF activity monitor',
        'Exec=' + command, 'Icon=' + str(project / 'icon.svg'),
        'Terminal=false', 'Categories=Utility;Science;', 'Keywords=NRF24;WiFi;Bluetooth;SDR;Radio;Monitor;', '',
    ]))
    if panel:
        lines = panel_file.read_text().splitlines()
        start = next((i for i, line in enumerate(lines) if line.strip() == '[panel]'), None)
        if start is None:
            raise ValueError('wf-panel-pi configuration has no [panel] section')
        end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith('[')), len(lines))
        for i in range(start + 1, end):
            if lines[i].strip().startswith('launchers='):
                entries = lines[i].split('=', 1)[1].split()
                if 'scanner-darkly' not in entries:
                    entries.append('scanner-darkly')
                lines[i] = 'launchers=' + ' '.join(entries)
                break
        else:
            lines.insert(end, 'launchers=scanner-darkly')
        preserve(panel_file)
        panel_file.write_text('\n'.join(lines) + '\n')
    return launcher


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--panel', action='store_true', help='Also add the app to an existing wf-panel-pi panel')
    connection = parser.add_mutually_exclusive_group()
    connection.add_argument('--port', help='Optional serial port to connect automatically when opening the launcher')
    connection.add_argument('--auto-connect', action='store_true', help='Discover the board and reconnect after USB changes')
    args = parser.parse_args()
    try:
        launcher = install(Path(__file__).resolve().parents[1], Path.home(), args.panel, args.port, args.auto_connect)
    except (ValueError, OSError) as exc:
        parser.exit(1, str(exc) + '\n')
    print(f'Installed: {launcher}')
    if args.panel:
        print('Panel entry saved. Log out/in or restart your panel to display the icon.')
