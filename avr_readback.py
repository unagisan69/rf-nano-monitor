#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only STK500v1 backup/verification using small reads for RF-Nano bootloaders."""
import argparse
import hashlib
from pathlib import Path
import time
import serial


def synchronize(conn):
    conn.rts = False
    conn.dtr = False
    time.sleep(.2)
    conn.reset_input_buffer()
    conn.dtr = True
    conn.rts = True
    time.sleep(.1)
    for _ in range(8):
        conn.write(b"\x30\x20")
        if conn.read(2) == b"\x14\x10":
            break
    else:
        raise RuntimeError("Bootloader did not synchronize")
    conn.write(b"\x75\x20")
    if conn.read(5) != b"\x14\x1e\x95\x0f\x10":
        raise RuntimeError("Unexpected bootloader signature")
    conn.write(b"\x50\x20")
    if conn.read(2) != b"\x14\x10":
        raise RuntimeError("Bootloader rejected program mode")


def read_flash(port):
    with serial.Serial(port, 115200, timeout=.5, exclusive=True) as conn:
        result = bytearray()
        for offset in range(0, 32768, 64):
            # The factory bootloader watchdog can expire during a long read.
            # Re-enter it for each 4 KiB segment; no flash writes are performed.
            if offset % 4096 == 0:
                synchronize(conn)
            word = offset // 2
            conn.write(bytes([0x55, word & 255, word >> 8, 0x20]))
            if conn.read(2) != b"\x14\x10":
                raise RuntimeError(f"Address rejected at {offset:#x}")
            conn.write(b"\x74\x00\x40\x46\x20")
            response = conn.read(66)
            if len(response) != 66 or response[0] != 0x14 or response[-1] != 0x10:
                raise RuntimeError(f"Flash read failed at {offset:#x}: response length {len(response)}")
            result.extend(response[1:-1])
            conn.write(b"\x30\x20")
            if conn.read(2) != b"\x14\x10":
                raise RuntimeError(f"Bootloader lost sync at {offset:#x}")
        conn.write(b"\x51\x20")
        conn.read(2)
        return bytes(result)


def hex_bytes(path):
    memory = {}
    base = 0
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        raw = bytes.fromhex(line.strip()[1:])
        if sum(raw) & 255:
            raise ValueError("Invalid Intel HEX checksum")
        count, addr, kind = raw[0], int.from_bytes(raw[1:3], 'big'), raw[3]
        if kind == 0:
            memory.update((base + addr + i, b) for i, b in enumerate(raw[4:4 + count]))
        elif kind == 4:
            base = int.from_bytes(raw[4:6], 'big') << 16
    return memory


def intel_hex(data):
    lines = []
    for offset in range(0, len(data), 16):
        chunk = data[offset:offset + 16]
        record = bytes([len(chunk), offset >> 8, offset & 255, 0]) + chunk
        lines.append(':' + (record + bytes([-sum(record) & 255])).hex().upper())
    return '\n'.join(lines + [':00000001FF']) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default='/dev/ttyUSB0')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--backup', type=Path)
    action.add_argument('--verify', type=Path)
    args = parser.parse_args()
    data = read_flash(args.port)
    if args.backup:
        # Independent second read prevents saving a merely well-framed but unstable backup.
        if read_flash(args.port) != data:
            raise RuntimeError('Independent flash backup reads disagree')
        args.backup.parent.mkdir(parents=True, exist_ok=True)
        args.backup.with_suffix('.bin').write_bytes(data)
        args.backup.with_suffix('.hex').write_text(intel_hex(data))
        args.backup.with_suffix('.sha256').write_text(hashlib.sha256(data).hexdigest() + '\n')
        print('Verified 32768-byte backup (two matching reads)')
    else:
        memory = hex_bytes(args.verify)
        if not memory or any(addr >= len(data) or data[addr] != b for addr, b in memory.items()):
            raise RuntimeError('Program readback does not match compiled firmware')
        print(f'Firmware verified: {len(memory)} programmed bytes match readback')
