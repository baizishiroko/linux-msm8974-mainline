#!/usr/bin/env python3
"""Prepare an Android 12 LIQUID display trial from the last installed p12 files."""
import argparse
import gzip
import sys
from pathlib import Path
import subprocess
import tempfile
from xml.etree import ElementTree


RC = 'vendor/etc/init/liquid-msm8974.rc'
USB = 'vendor/bin/liquid-usb-setup.sh'
FEATURES = 'vendor/etc/permissions/handheld_core_hardware.xml'
UNAVAILABLE = ('bluetooth', 'bluetooth_le', 'nfc', 'nfc.any', 'nfc.hce')
SERIAL_MODE = '''if grep -qw androidboot.liquid_serial=1 /proc/cmdline; then
    echo LQ_SERIAL_CONSOLE_ACTIVE > /dev/kmsg
    exit 0
fi
'''


def configure_display_trial(root):
    """Update existing inodes so the Android labels, owners and modes survive."""
    rc = root / RC
    lines = []
    original = rc.read_text().splitlines()
    if original.count('on early-init') != 1:
        raise ValueError('expected a single LIQUID early-init action')
    for line in original:
        if line.startswith('service liquid_logcat '):
            line = ('service liquid_logcat /system/bin/logcat -b main,system,crash '
                    '-v threadtime libprocessgroup:S AndroidRuntime:V ActivityManager:I *:W')
        if line.startswith('service liquid_boot_report '):
            line = ('service liquid_boot_report /system/bin/sh -c "getprop | grep -E '
                    "'sys.boot_completed|sys.system_server.start_count|ro.build.version.release|"
                    "init.svc.surfaceflinger|init.svc.zygote|ro.hardware.gralloc' > /dev/kmsg\"")
        if line.strip().startswith('mount tmpfs tmpfs /metadata') and line in lines:
            continue
        lines.append(line)
        # The stock animation keeps the compositor busy for minutes after
        # service.bootanim.exit=1 when the device uses software rendering.
        if line == 'on early-init' and '    setprop debug.sf.nobootanimation 1' not in original:
            lines.append('    setprop debug.sf.nobootanimation 1')
    rc.write_text('\n'.join(lines) + '\n')

    usb = root / USB
    script = usb.read_text()
    if not script.startswith('#!/system/bin/sh\n'):
        raise ValueError('unexpected LIQUID USB setup script')
    if SERIAL_MODE not in script:
        usb.write_text(script.replace('\n', '\n' + SERIAL_MODE, 1))

    # System and vendor XMLs both advertise radios. SystemConfig applies
    # unavailable-feature after reading all partitions, including the GSI.
    features = root / FEATURES
    text = features.read_text()
    xml = ElementTree.fromstring(text)
    present = {e.get('name') for e in xml.findall('unavailable-feature')}
    additions = ''.join(f'    <unavailable-feature name="android.hardware.{name}" />\n'
                        for name in UNAVAILABLE if f'android.hardware.{name}' not in present)
    text = text.replace('</permissions>', additions + '</permissions>')
    parsed = ElementTree.fromstring(text)
    if len(parsed.findall('unavailable-feature')) < len(UNAVAILABLE):
        raise ValueError('unexpected hardware feature XML')
    features.write_text(text)


def prepare(image, stage, output):
    paths = [line.split()[0] for line in (stage / 'lq_patch.list').read_text().splitlines()]
    if len(paths) != 6 or paths[:2] != [RC, USB]:
        raise ValueError('expected the six-file LIQUID A12-20 p12 patch')
    output.mkdir(parents=True, exist_ok=False)
    candidate = output / 'system-a12-liquid.raw.img'
    subprocess.run(['cp', '--sparse=always', image, candidate], check=True)
    with tempfile.TemporaryDirectory() as mount:
        root = Path(mount)
        subprocess.run(['mount', '-o', 'loop,rw,nosuid,nodev,noexec', candidate, root], check=True)
        try:
            for index, path in enumerate(paths):
                dest = (root / path).resolve(strict=True)
                if not dest.is_relative_to(root) or not dest.is_file():
                    raise ValueError('invalid destination')
                dest.write_bytes((stage / f'stage_{index}.bin').read_bytes())
            configure_display_trial(root)
            # Only these three files differ from the last verified device patch.
            for index, name in enumerate((RC, USB, FEATURES)):
                (output / f'stage_{index}.bin').write_bytes((root / name).read_bytes())
            (output / 'lq_patch.list').write_text(''.join(
                f'{name} /lqstg_{index}\n' for index, name in enumerate((RC, USB, FEATURES))))
        finally:
            subprocess.run(['umount', root], check=True)
    subprocess.run(['e2fsck', '-fn', candidate], check=True)


def build_patch_rescue(template, output, *, helper=None):
    """Repack the verified watch-patch ramdisk with the staged files."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pack_boot import pack_image, parse_image
    from build_rescue_boot import read_cpio, write_cpio

    header, parts = parse_image(template)
    entries = read_cpio(gzip.decompress(parts[1]))
    names = {entry[10]: i for i, entry in enumerate(entries)}
    if 'sbin/lqblk' not in names or 'lq_patch.list' not in names:
        raise ValueError('expected a LIQUID watch-patch rescue')
    updates = {'lq_patch.list': (output / 'lq_patch.list').read_bytes()}
    entries_list = updates['lq_patch.list'].decode().splitlines()
    if not entries_list:
        raise ValueError('empty patch')
    for i, line in enumerate(entries_list):
        if line.split()[1:] != [f'/lqstg_{i}']:
            raise ValueError('unexpected stage name')
        updates[f'lqstg_{i}'] = (output / f'stage_{i}.bin').read_bytes()
    if helper is not None:
        updates['sbin/lqblk'] = helper.read_bytes()
    for name, data in updates.items():
        index = names[name]
        entries[index] = (*entries[index][:11], data)
    entries = [e for e in entries if not e[10].startswith('lqstg_') or e[10] in updates]
    image = output / 'boot-rescue-display.img'
    with tempfile.TemporaryDirectory() as tmp:
        kernel, ramdisk, dt = (Path(tmp) / part for part in ('kernel', 'ramdisk', 'dt'))
        kernel.write_bytes(parts[0])
        ramdisk.write_bytes(gzip.compress(write_cpio(entries), mtime=0))
        dt.write_bytes(parts[3])
        pack_image(kernel_path=kernel, ramdisk_path=ramdisk, dt_path=dt,
                   second_path=None, output_path=image, board_name=header['board_name'],
                   **{key: header[key] for key in ('cmdline', 'kernel_addr', 'ramdisk_addr',
                                                   'tags_addr', 'second_addr', 'page_size')})
    check, payload = parse_image(image)
    if not check['id_matches_payload'] or payload[0] != parts[0] or payload[3] != parts[3]:
        raise ValueError('rescue payload mismatch')
    actual = {e[10]: e[11] for e in read_cpio(gzip.decompress(payload[1]))}
    if any(actual[name] != data for name, data in updates.items()):
        raise ValueError('rescue ramdisk mismatch')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('stage', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--rescue', type=Path, help='verified LIQUID patch2 boot image')
    args = parser.parse_args()
    prepare(args.image, args.stage, args.output)
    if args.rescue:
        build_patch_rescue(args.rescue, args.output)
