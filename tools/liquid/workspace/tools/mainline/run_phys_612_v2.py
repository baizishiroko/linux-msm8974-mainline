"""Physically boot LIQUID Linux 6.12 candidate, auto-recover, and pull raw RAM kernel log.

Never flashes any partition. Recovery path prefers `fastboot reboot` into stock
4.3 (which does not touch 0x7fa00000) rather than booting 3.4.113 which would.
"""
import argparse
import json
import re
import struct
import subprocess as sp
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from pack_boot import parse_image

ADB = r'D:/UotanToolbox_Windows_x64_3.5.0/Bin/platform-tools/adb.exe'
FASTBOOT = r'D:/UotanToolbox_Windows_x64_3.5.0/Bin/platform-tools/fastboot.exe'
DUMPMEM = ROOT / 'tools/mainline/dumpmem-arm'


def run(cmd, timeout=15):
    try:
        p = sp.run([str(x) for x in cmd], capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).decode('utf-8', 'replace').strip(), p.stdout
    except sp.TimeoutExpired:
        return 124, 'timeout', b''


def sha(path):
    import hashlib
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def adb_devices():
    rc, text, _ = run([ADB, 'devices', '-l'])
    if rc:
        return []
    return [l.split()[0] for l in text.splitlines()
            if re.match(r'^\S+\s+device\s+', l)
            and any(w in l.split() for w in ('product:msm8974', 'product:liquid'))
            and 'msm8974' in l]


def fastboot_devices():
    rc, text, _ = run([FASTBOOT, 'devices'], timeout=5)
    if rc:
        return []
    return [l.split()[0] for l in text.splitlines() if re.match(r'^\S+\s+fastboot\b', l)]


def new_usb_serial_ports():
    rc, text, _ = run(['powershell', '-NoProfile', '-Command',
                       "Get-CimInstance Win32_PnPEntity -Filter \"DeviceID like 'USB%'\" | "
                       "Where-Object { $_.Name -match 'COM[0-9]+' } | "
                       "ForEach-Object { \"$($_.Name)|$($_.DeviceID)\" }"], timeout=8)
    out = {}
    for line in text.splitlines():
        if '|' in line and '9025' not in line and 'COM' in line:
            name, devid = line.split('|', 1)
            m = re.search(r'COM(\d+)', name)
            if m:
                out[m.group(0)] = devid
    return out


def identify_adb(unit):
    rc, dev, _ = run([ADB, '-s', unit, 'shell', 'getprop ro.product.device'])
    rc2, plat, _ = run([ADB, '-s', unit, 'shell', 'cat /sys/devices/soc0/hw_platform'])
    rc3, su, _ = run([ADB, '-s', unit, 'shell', 'su 0 id -u'])
    rc4, batt, _ = run([ADB, '-s', unit, 'shell', 'cat /sys/class/power_supply/battery/capacity'])
    return (rc == 0 and dev == 'msm8974' and rc2 == 0 and plat == 'Liquid'
            and rc3 == 0 and su == '0' and rc4 == 0 and int(batt) >= 50)


def extract_lq6d(raw):
    sig_magic = 0x4C513644
    if len(raw) < 32:
        return None, 'short read'
    magic, pos, total, rsv = struct.unpack_from('<4I', raw, 0)
    data = raw[16:]
    cap = len(data)
    info = {'magic_hex': hex(magic), 'pos': pos, 'total_written': total, 'reserved': rsv}
    if magic != sig_magic:
        return None, info
    if total <= cap:
        used = min(pos, total, cap)
        text_bytes = data[:used]
        info['wrapped'] = False
    else:
        pos %= cap
        text_bytes = data[pos:] + data[:pos]
        info['wrapped'] = True
    text = text_bytes.decode('utf-8', 'replace')
    info['extracted_chars'] = len(text)
    return text, info


def pull_raw_ram(unit, report):
    rc, out, _ = run([ADB, '-s', unit, 'push', DUMPMEM, '/data/local/tmp/dumpmem_lq'], timeout=20)
    if rc:
        return False, f'push failed: {out}'
    run([ADB, '-s', unit, 'shell', 'su 0 chmod 755 /data/local/tmp/dumpmem_lq'])
    rc, out, _ = run([ADB, '-s', unit, 'shell',
                      'su 0 sh -c "/data/local/tmp/dumpmem_lq 0x7fa00000 0x100000 > /data/local/tmp/lq6d.raw 2>/data/local/tmp/lq6d.err; chmod 644 /data/local/tmp/lq6d.raw; ls -l /data/local/tmp/lq6d.raw; cat /data/local/tmp/lq6d.err"'], timeout=30)
    dest = report / 'phys-7fa00000.bin'
    rc_pull, out_pull, _ = run([ADB, '-s', unit, 'pull', '/data/local/tmp/lq6d.raw', dest], timeout=30)
    run([ADB, '-s', unit, 'shell', 'su 0 rm -f /data/local/tmp/dumpmem_lq /data/local/tmp/lq6d.raw /data/local/tmp/lq6d.err'])
    if rc_pull != 0 or not dest.exists():
        return False, f'pull failed: {out_pull}'
    raw = dest.read_bytes()
    text, info = extract_lq6d(raw)
    (report / 'lq6d-info.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    if text is not None:
        (report / 'kmsg-6.12.log').write_text(text, encoding='utf-8')
    return text is not None and len(text) > 200, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('tag')
    ap.add_argument('report', type=Path)
    ap.add_argument('--boot', action='store_true', help='actually execute fastboot boot')
    args = ap.parse_args()

    tag = args.tag.upper()
    folder = ROOT / 'out/ram62-v2' / tag
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    boot_img = folder / 'boot.img'
    assert sha(boot_img) == manifest['boot_sha256'], 'boot.img changed since packing'
    assert boot_img.stat().st_size <= 16777216
    header, parts = parse_image(boot_img)
    assert header['id_matches_payload'] and header['dt_size'] > 0
    assert parts[3][:4] == b'QCDT'

    args.report.mkdir(parents=True, exist_ok=False)
    events_path = args.report / 'events.jsonl'
    t0 = time.monotonic()

    def ev(name, **kw):
        row = {'sec': round(time.monotonic() - t0, 1), 'event': name, **kw}
        with events_path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(row) + '\n')
        print(json.dumps(row), flush=True)

    found = adb_devices()
    ev('initial_adb_devices', count=len(found))
    unit = None
    serial_fastboot = None
    if len(found) == 1:
        assert identify_adb(found[0]), 'LIQUID identity check failed'
        unit = found[0]
        ev('preflight_stock_ok')
    elif len(fastboot_devices()) >= 1:
        for s in fastboot_devices():
            rc, val, _ = run([FASTBOOT, '-s', s, 'getvar', 'product'], timeout=6)
            if re.search(r'product:\s*(?:msm8974|liquid)\b', val, re.I):
                serial_fastboot = s
                ev('preflight_already_in_fastboot')
                break
        assert serial_fastboot, 'no msm8974 fastboot target found'
    else:
        raise RuntimeError('LIQUID not found in ADB or fastboot')

    if not args.boot:
        ev('dry_run_done')
        return

    if unit:
        rc, out, _ = run([ADB, '-s', unit, 'reboot', 'bootloader'], timeout=10)
        assert rc == 0, f'reboot bootloader failed: {out}'
        ev('requested_bootloader')

    # Wait for verified msm8974 fastboot serial.
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        for s in fastboot_devices():
            rc, val, _ = run([FASTBOOT, '-s', s, 'getvar', 'product'], timeout=5)
            if re.search(r'product:\s*(?:msm8974|liquid)\b', val, re.I):
                serial_fastboot = s
                break
        if serial_fastboot:
            break
        time.sleep(1)
    assert serial_fastboot, 'target never reached verified fastboot'
    ev('in_fastboot_verified')

    assert sha(boot_img) == manifest['boot_sha256'], 'image modified'
    rc, out, _ = run([FASTBOOT, '-s', serial_fastboot, 'boot', boot_img], timeout=60)
    downloaded = rc == 0 and 'FAILED' not in out
    ev('fastboot_boot', accepted=downloaded, detail=out[:200])
    if not downloaded:
        # Leave device in fastboot or let user see; don't leave hanging.
        raise RuntimeError('fastboot boot rejected: ' + out[:200])

    serial_log_path = args.report / 'serial-live.log'
    serial_stop = threading.Event()
    serial_thread = None
    serial_port_holder = {}

    def serial_worker():
        import serial
        opened = None
        buf = open(serial_log_path, 'ab')
        while not serial_stop.is_set():
            if opened is None:
                # Check any new USB serial port (0525:a4a7 or Qualcomm ACM)
                ports = new_usb_serial_ports()
                for port, devid in ports.items():
                    if '0525' in devid.upper() or 'A4A7' in devid.upper() or 'A4A6' in devid.upper():
                        try:
                            opened = serial.Serial(port, 115200, timeout=0.5, write_timeout=0)
                            serial_port_holder['port'] = port
                            break
                        except Exception:
                            pass
            if opened is not None:
                try:
                    data = opened.read(4096)
                    if data:
                        buf.write(data)
                        buf.flush()
                except Exception:
                    try:
                        opened.close()
                    except Exception:
                        pass
                    opened = None
            serial_stop.wait(0.3)
        if opened is not None:
            opened.close()
        buf.close()

    serial_thread = threading.Thread(target=serial_worker, daemon=True)
    serial_thread.start()

    saw_fastboot = False
    saw_adb = False
    target_adb_unit = unit
    deadline = time.monotonic() + 95
    while time.monotonic() < deadline:
        # Check fastboot first (return to bootloader).
        for s in fastboot_devices():
            rc, val, _ = run([FASTBOOT, '-s', s, 'getvar', 'product'], timeout=4)
            if re.search(r'product:\s*(?:msm8974|liquid)\b', val, re.I):
                serial_fastboot = s
                saw_fastboot = True
                ev('returned_fastboot')
                break
        if saw_fastboot:
            break
        adbs = adb_devices()
        if adbs:
            u = adbs[0]
            rc, booted, _ = run([ADB, '-s', u, 'shell', 'getprop sys.boot_completed'], timeout=5)
            rc2, su, _ = run([ADB, '-s', u, 'shell', 'su 0 id -u'], timeout=5)
            if rc2 == 0 and su == '0':
                saw_adb = True
                target_adb_unit = u
                ev('returned_adb', boot_completed=(rc == 0 and booted == '1'))
                break
        time.sleep(2)

    # If device returned to fastboot, reboot to stock 4.3 (preserves 0x7fa00000!).
    if saw_fastboot:
        time.sleep(1)
        rc, out, _ = run([FASTBOOT, '-s', serial_fastboot, 'reboot'], timeout=15)
        ev('fastboot_reboot_to_stock', rc=rc, detail=out[:120])

    # Wait for stock ADB with root.
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline and not saw_adb:
        adbs = adb_devices()
        if adbs:
            u = adbs[0]
            rc, booted, _ = run([ADB, '-s', u, 'shell', 'getprop sys.boot_completed'], timeout=5)
            rc2, su, _ = run([ADB, '-s', u, 'shell', 'su 0 id -u'], timeout=5)
            if rc == 0 and booted == '1' and rc2 == 0 and su == '0':
                saw_adb = True
                target_adb_unit = u
                ev('stock_adb_ready')
                break
        time.sleep(2)

    serial_stop.set()
    if serial_thread:
        serial_thread.join(timeout=3)

    pulled = False
    pull_info = None
    if saw_adb and target_adb_unit:
        pulled, pull_info = pull_raw_ram(target_adb_unit, args.report)
        ev('raw_ram_pull', ok=pulled, info=pull_info)

    kmsg_text = (args.report / 'kmsg-6.12.log').read_text(encoding='utf-8', errors='replace') \
        if (args.report / 'kmsg-6.12.log').exists() else ''
    serial_text = serial_log_path.read_text(encoding='utf-8', errors='replace') \
        if serial_log_path.exists() else ''

    ram62_lines = [l for l in (kmsg_text + '\n' + serial_text).splitlines()
                   if 'RAM62V2-' + tag in l or 'LIQUID62:' in l]
    summary = {
        'tag': tag, 'downloaded': downloaded,
        'saw_fastboot_return': saw_fastboot, 'saw_adb_return': saw_adb,
        'stock_returned': saw_adb and target_adb_unit is not None,
        'raw_ram_log_pulled': pulled,
        'serial_live_bytes': len(serial_text.encode('utf-8', 'replace')),
        'kmsg_log_chars': len(kmsg_text),
        'kernel_612_seen': ('Linux version 6.12' in kmsg_text or 'Linux version 6.12' in serial_text),
        'panic': 'Kernel panic' in kmsg_text or 'Kernel panic' in serial_text,
        'oops': ('Oops' in kmsg_text or 'Oops' in serial_text),
        'markers': ram62_lines[:80],
        'partition_flash_performed': False,
    }
    (args.report / 'result.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    ev('done', result={k: summary[k] for k in ('downloaded', 'stock_returned', 'raw_ram_log_pulled',
                                              'kernel_612_seen', 'panic', 'kmsg_log_chars')})
    if ram62_lines:
        print('=== KEY MARKERS ===')
        for l in ram62_lines[:60]:
            print(l[:200])


if __name__ == '__main__':
    main()
