"""Run the approved RAM12 diagnostic and recover without flashing partitions."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess as sp
import struct
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from pack_boot import parse_image
from pack_ram_test import MAINLINE_CMDLINE

spec = importlib.util.spec_from_file_location('ram11_board', ROOT / 'tools/ram11/test_board.py')
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
require = legacy.require
sha = legacy.sha
ADB = 'D:/UotanToolbox_Windows_x64_3.5.0/Bin/platform-tools/adb.exe'
FASTBOOT = 'D:/UotanToolbox_Windows_x64_3.5.0/Bin/platform-tools/fastboot.exe'


def execute(*args, timeout=10):
    executable = {'adb': ADB, 'fastboot': FASTBOOT}.get(str(args[0]), str(args[0]))
    try:
        proc = sp.run([executable, *map(str, args[1:])], capture_output=True, timeout=timeout)
        return proc.returncode, (proc.stdout + proc.stderr).decode('utf-8', 'replace').strip()
    except sp.TimeoutExpired:
        return 124, ''


legacy.execute = execute


def console_markers(text, tag):
    require(re.fullmatch(r'[0-9A-F]{6}', tag), 'invalid test tag')
    prefix = re.compile(r'^(?:<[0-7]>)?(?:\[ *[0-9]+\.[0-9]+\] *)?RAM12-' + tag + r' (.{1,130})$')
    allowed = re.compile(
        r'begin|return=bootloader|mount=failed|storage=unexpected|'
        r'binder=-?[0-9]{1,3} hw=-?[0-9]{1,3} vnd=-?[0-9]{1,3}|'
        r'command=(?:sh|toybox) exit=-?[0-9]{1,3} signal=[0-9]{1,3} match=[01] bytes=[0-9]{1,4}|'
        r'command=(?:sh|toybox) stderr_bytes=[0-9]{1,4} linkerconfig=[01]|'
        r'kernel_expected=(?:3\.4\.113|6\.12\.0) match=[01]|'
        r'command=(?:sh|toybox) timeout=1|display=[0-9]{1,5}x[0-9]{1,5}|'
        r'flags=[0-9A-F]{4} usb=[01]')
    return [match[1] for line in text.splitlines()
            if (match := prefix.fullmatch(line)) and allowed.fullmatch(match[1])]


def validate_candidate(tag, mainline=False):
    require(re.fullmatch(r'[0-9A-F]{6}', tag), 'invalid test tag')
    folder = ROOT / ('out/ram62-proof' if mainline else 'out/ram12-proof') / tag
    manifest = json.loads((folder / 'manifest.json').read_text())
    reference = json.loads((legacy.PROBE / 'probe-491873.json').read_text())
    proven = json.loads((legacy.PROBE / 'probe-2FF7F1.json').read_text())
    image = folder / 'boot.img'
    require(manifest['tag'] == tag and sha(image) == manifest['boot_sha256'] and
            manifest.get('linux_612_candidate', False) == mainline, 'candidate changed')
    header, parts = parse_image(image)
    old_header, old_parts = parse_image(legacy.PROBE / 'probe-491873.img')
    require(sha(legacy.PROBE / 'probe-491873.img') == reference['boot'] and
            header['id_matches_payload'] and old_header['id_matches_payload'] and
            not parts[2] and
            header['cmdline'] == (MAINLINE_CMDLINE if mainline else old_header['cmdline']) and
            all(header[k] == old_header[k] for k in
                ('kernel_addr', 'ramdisk_addr', 'tags_addr', 'page_size')) and
            image.stat().st_size <= 16777216, 'candidate boot envelope changed')
    for key in (('baseline',) if mainline else ('kernel', 'dt', 'config', 'baseline')):
        require(manifest[key + '_sha256'] == reference[key] == proven[key],
                'candidate differs from physically tested recovery envelope')
    if mainline:
        kernel_dir = ROOT / 'out/upgrade-612-physical-01'
        meta = json.loads((kernel_dir / 'manifest.json').read_text())
        require(meta['source_commit'] == '432e2be01cde748af2e0b1c2288964655cfae005',
                'mainline source mismatch')
        for name, digest in meta['files'].items():
            require(sha(kernel_dir / name) == digest, 'mainline artifact changed')
        require(parts[0] == (kernel_dir / 'zImage').read_bytes(), 'mainline kernel mismatch')
        entry = struct.unpack_from('<6I', parts[3], 12)
        require(parts[3][:12] == old_parts[3][:12] and entry[:4] == (126, 9, 0, 0x20000) and
                entry[4] == 4096 and
                parts[3][4096:4096 + entry[5]] == (kernel_dir / 'liquid-ramtest.dtb').read_bytes(),
                'mainline board envelope mismatch')
    else:
        kernel_dir = legacy.PROBE
        require(parts[0] == old_parts[0] and parts[3] == old_parts[3], 'legacy envelope changed')
    config = (kernel_dir / 'kernel.config').read_text()
    require(sha(kernel_dir / 'kernel.config') == manifest['config_sha256'] and
            not re.search(r'^CONFIG_(MMC|MMC_.+|USB_STORAGE|MSM_DLOAD_MODE)=[ym]', config, re.M),
            'storage isolation mismatch')
    require(sha(legacy.BASE) == manifest['baseline_sha256'], 'recovery image changed')
    return image, manifest


def main(tag, report, go, mainline=False):
    image, manifest = validate_candidate(tag, mainline)
    report.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    event_file = report / 'events.jsonl'

    def event(name, **values):
        row = dict(seconds=round(time.monotonic() - started, 1), event=name, **values)
        with event_file.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row) + '\n')
        print(json.dumps(row), flush=True)

    found = legacy.devices()
    require(len(found) == 1, 'ambiguous or absent LIQUID target')
    unit = found[0]
    require(unit not in legacy.bootloaders(), 'target has conflicting USB states')
    legacy.identify(unit)
    console_before = execute('adb', '-s', unit, 'shell', 'su 0 ls /proc/last_kmsg')[1] == '/proc/last_kmsg'
    event('preflight_passed', board='Liquid', storage_isolated=True,
          stock_boot_verified=True, persistent_console_before=console_before,
          observability='USB result descriptor plus last_kmsg after known baseline return')
    if not go:
        return

    accepted = False
    observed = None
    markers = []
    restored = False
    version_seen = False
    try:
        require(execute('adb', '-s', unit, 'reboot', 'bootloader')[0] == 0, 'reboot request failed')
        event('requested_bootloader')
        until = time.monotonic() + 55
        while time.monotonic() < until and unit not in legacy.bootloaders():
            time.sleep(1)
        require(unit in legacy.bootloaders(), 'verified bootloader absent')
        rc, value = execute('fastboot', '-s', unit, 'getvar', 'product')
        require(rc == 0 and re.search(r'product:\s*(?:msm8974|liquid)\b', value, re.I),
                'unexpected bootloader product')
        require(sha(image) == manifest['boot_sha256'], 'candidate changed before download')
        accepted = legacy.boot(unit, image)
        event('ram_download', accepted=accepted)
        require(accepted, 'RAM download failed')
        until = time.monotonic() + 125
        while time.monotonic() < until:
            if unit in legacy.bootloaders():
                event('automatic_bootloader_return')
                break
            if unit in legacy.devices():
                event('automatic_stock_return')
                break
            rc, value = execute('pnputil', '/enum-devices', '/connected', '/bus', 'USB', timeout=4)
            match = re.search(r'LQ12' + tag + r'([0-9A-F]{4})', value.replace('\0', ''), re.I)
            if match and observed is None:
                observed = match[1].upper()
                event('usb_probe', flags=observed)
            time.sleep(1)
    finally:
        if unit in legacy.bootloaders():
            require(sha(legacy.BASE) == manifest['baseline_sha256'], 'recovery image changed')
            ok = legacy.boot(unit, legacy.BASE)
            event('baseline_download', accepted=ok)
            if not ok and unit in legacy.bootloaders():
                event('stock_reboot_requested', accepted=execute('fastboot', '-s', unit, 'reboot')[0] == 0)
        until = time.monotonic() + 165
        while time.monotonic() < until:
            if unit in legacy.devices() and execute('adb', '-s', unit, 'shell',
                                                    'getprop sys.boot_completed')[1] == '1':
                restored = True
                break
            time.sleep(2)
        event('stock_boot_completed', ok=restored)
        if restored:
            legacy.identify(unit)
            event('stock_identity_and_boot_verified')
            rc, previous = execute('adb', '-s', unit, 'shell', 'su 0 cat /proc/last_kmsg', timeout=20)
            markers = console_markers(previous, tag) if rc == 0 else []
            version_seen = bool(re.search(r'Linux version 6\.12\.0-liquid-ramtest', previous))
            for item in markers:
                event('kernel_marker', result=item)
            event('console_summary', markers=len(markers),
                  linux_612_version_seen=version_seen,
                  deadline_armed=('LIQUID62: legacy console ready, rescue deadline armed' if mainline
                                  else 'RAM11: rescue deadline armed') in previous,
                  deadline_fired=('LIQUID62: kernel deadline' if mainline
                                  else 'RAM11: kernel deadline') in previous,
                  panic='Kernel panic' in previous, oops='Internal error: Oops' in previous,
                  warnings=len(re.findall(r'WARNING:', previous)))
        log_flags = [m[6:10] for m in markers if re.fullmatch(r'flags=[0-9A-F]{4} usb=[01]', m)]
        flags = observed or (log_flags[-1] if log_flags else None)
        success = (accepted and restored and flags is not None and int(flags, 16) & 0x3F == 0x3F
                   and (not mainline or version_seen))
        summary = dict(scope=manifest['scope'], tag=tag, downloaded=accepted,
                       usb_flags=observed, kernel_flags=log_flags[-1] if log_flags else None,
                       stock_return_verified=restored, partial_userspace_pass=success,
                       kernel_markers=markers, full_android_boot=False,
                       linux_612_tested=mainline and accepted and version_seen,
                       partition_flash_performed=False)
        (report / 'result.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
        require(restored, 'stock return not verified; inspect target before further work')
    require(success, 'RAM12 diagnostic did not pass; use saved kernel markers')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    parser.add_argument('report', type=Path)
    parser.add_argument('--boot', action='store_true')
    parser.add_argument('--mainline', action='store_true')
    args = parser.parse_args()
    main(args.tag, args.report, args.boot, args.mainline)
