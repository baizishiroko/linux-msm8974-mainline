"""Pack Linux 6.12 (with appended DTB) + Android 12 RAM probe into a LIQUID boot image."""
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import re
import secrets
import struct
import subprocess as sp
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from pack_boot import parse_image, pack_image

CMDLINE = ('console=ttyGS0 console=lqram maxcpus=1 cpuidle.off=1 '
           'clk_ignore_unused regulator_ignore_unused reboot=w panic=5 '
           'NODLOAD=1 loglevel=8 ignore_loglevel')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def command(*args, **kw):
    return sp.check_output(list(map(str, args)), timeout=40, **kw)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', default=None)
    args = parser.parse_args()
    tag = args.tag or secrets.token_hex(3).upper()
    require(re.fullmatch(r'[0-9A-F]{6}', tag), 'tag must be 6 uppercase hex chars')

    out = ROOT / 'out/ram62-v2' / tag
    require(not out.exists(), f'{out} already exists')
    out.mkdir(parents=True)

    kernel_dir = ROOT / 'out/upgrade-612-physical-02'
    meta = json.loads((kernel_dir / 'manifest.json').read_text())
    for name, digest in meta['files'].items():
        require(sha((kernel_dir / name).read_bytes()) == digest, f'artifact changed: {name}')
    kernel = (kernel_dir / 'zImage').read_bytes()
    dtb = (kernel_dir / 'liquid-ramtest-v2.dtb').read_bytes()
    require(kernel.endswith(dtb), 'kernel zImage is missing appended DTB')
    cfg = (kernel_dir / 'kernel.config').read_bytes()
    require(not re.search(rb'^CONFIG_(MMC|MMC_.+|USB_STORAGE|USB_UAS|USB_MASS_STORAGE)=[ym]', cfg, re.M),
            'storage isolation check failed')
    for kv in (b'CONFIG_ARM_APPENDED_DTB=y\n', b'CONFIG_CMDLINE_FORCE=y\n',
               b'CONFIG_USB_G_SERIAL=y\n', b'CONFIG_ANDROID_BINDER_IPC=y\n'):
        require(kv in cfg, f'missing config {kv!r}')

    # Use the physically proven QCDT table for aboot's dt image slot. aboot picks
    # its own entry (or passes ATAGs); our kernel uses its appended DTB and merges
    # ATAG memory/initrd/cmdline into it via ARM_ATAG_DTB_COMPAT.
    envelope = ROOT / 'out/ram11-proof/probe-491873.img'
    proof = json.loads(envelope.with_suffix('.json').read_text())
    require(sha(envelope.read_bytes()) == proof['boot'], 'reference envelope drift')
    old_h, (_, _, second, qcdt, _) = parse_image(envelope)
    require(qcdt[:4] == b'QCDT' and not second, 'QCDT envelope mismatch')

    # Sanity check that decompressed kernel _end stays well below ramdisk_addr.
    symbols = (kernel_dir / 'System.map').read_text()
    end = re.search(r'^([0-9a-fA-F]+) [A-Za-z] _end$', symbols, re.M)
    require(end is not None, '_end not found')
    end_off = int(end.group(1), 16) - 0xC0000000
    require(old_h['kernel_addr'] + end_off < old_h['ramdisk_addr'],
            f'kernel end {old_h["kernel_addr"] + end_off:#x} overlaps ramdisk {old_h["ramdisk_addr"]:#x}')

    image = Path('/root/a12/liquid-a12-02/candidate.img')
    inventory = json.loads((ROOT / 'audit/liquid-a12/system-02/files.json').read_text())
    work = Path('/root/a12/ram-tests') / f'v2-{tag}'
    require(not work.exists(), f'{work} exists')
    work.mkdir(parents=True)
    payload = work / 'payload'
    payload.mkdir()
    files = {}
    runtime = '/system/system_ext/apex/com.android.runtime'
    pending = [('/system/bin/sh', '/system/bin/sh'), ('/system/bin/toybox', '/system/bin/toybox'),
               (runtime + '/bin/linker', '/system/bin/linker')]
    while pending:
        source, target = pending.pop(0)
        if target in files:
            continue
        m = inventory[source.lstrip('/')]
        require(m['sha256'] and m['target'] is None, f'not regular file: {source}')
        data = sp.run(['debugfs', '-R', 'cat ' + source, str(image)],
                      capture_output=True, check=True, timeout=40).stdout
        require(sha(data) == m['sha256'] and data[:6] == bytes([127, 69, 76, 70, 1, 1]) and
                data[18:20] == bytes([40, 0]), f'ELF mismatch: {source}')
        dest = payload / target.lstrip('/')
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        dest.chmod(0o755)
        files[target] = {'source': source, 'sha256': sha(data)}
        dyn = command('readelf', '-d', dest, text=True)
        for line in dyn.splitlines():
            if '(NEEDED)' not in line:
                continue
            lib = line.split('[', 1)[1].split(']', 1)[0]
            require(re.fullmatch(r'[A-Za-z0-9_.+-]+[.]so', lib) is not None, 'lib name')
            original = '/system/lib/' + lib
            ref = inventory.get(original.lstrip('/'))
            require(ref is not None, 'missing dep ' + original)
            if ref['target']:
                require(ref['target'] == '/apex/com.android.runtime/lib/bionic/' + lib, 'alias')
                original = runtime + '/lib/bionic/' + lib
            pending.append((original, '/system/lib/' + lib))

    loader_config = ('dir.system = /system/bin\n[system]\n'
                     'namespace.default.isolated = false\n'
                     'namespace.default.search.paths = /system/lib\n')
    ld_dest = payload / 'linkerconfig/ld.config.txt'
    ld_dest.parent.mkdir(parents=True, exist_ok=True)
    ld_dest.write_bytes(loader_config.encode())

    compilers = list(Path('/usr/bin').glob('arm-linux-*-gcc'))
    require(len(compilers) == 1, 'ARM cross compiler count')
    cc = compilers[0]
    command(cc, '-static', '-Os', '-s', '-Wall', '-Wextra',
            '-DRUN_TAG="' + tag + '"', ROOT / 'tools/mainline/phys_init_v2.c', '-o', work / 'init')
    require('INTERP' not in command('readelf', '-l', work / 'init', text=True), 'init not static')

    # Offline ARM smoke check of extracted sh/toybox under qemu-arm.
    for program, args, want in [('sh', ['-c', 'echo LQ$((6*5))'], b'LQ30\n'),
                                ('toybox', ['id', '-u'], b'0\n')]:
        proc = sp.run(['unshare', '--pid', '--fork', '--mount-proc', 'qemu-arm', '-L', str(payload),
                       '-E', 'LD_LIBRARY_PATH=' + str(payload / 'system/lib'),
                       str(payload / 'system/bin' / program), *args], capture_output=True, timeout=15)
        require(proc.returncode == 0 and proc.stdout == want and not proc.stderr,
                f'ARM self-test failed: {program} rc={proc.returncode} out={proc.stdout!r} err={proc.stderr!r}')

    dirs = {'/dev', '/proc', '/sys', '/system', '/system/bin', '/system/lib', '/linkerconfig'}
    entries = ['dir ' + p + ' 0755 0 0' for p in sorted(dirs)]
    entries.append('file /init ' + str(work / 'init') + ' 0755 0 0')
    for target in sorted(files):
        entries.append('file ' + target + ' ' + str(payload / target.lstrip('/')) + ' 0555 0 0')
    entries.append('file /linkerconfig/ld.config.txt ' + str(ld_dest) + ' 0444 0 0')
    for name, major, minor, mode in [('console', 5, 1, '0600'), ('null', 1, 3, '0666'),
                                     ('ttyGS0', 4, 64, '0660'), ('kmsg', 1, 11, '0600')]:
        entries.append(f'nod /dev/{name} {mode} 0 0 c {major} {minor}')
    archive = command('/root/liquid-mainline/build-liquid/usr/gen_init_cpio', '-t', '0', '-',
                      input=('\n'.join(entries) + '\n').encode())
    (work / 'ramdisk.gz').write_bytes(gzip.compress(archive, mtime=0))
    qcdt_path = work / 'dt.img'
    qcdt_path.write_bytes(qcdt)

    boot = out / 'boot.img'
    pack_image(kernel_path=kernel_dir / 'zImage', ramdisk_path=work / 'ramdisk.gz',
               dt_path=qcdt_path, output_path=boot, cmdline=CMDLINE,
               kernel_addr=old_h['kernel_addr'], ramdisk_addr=old_h['ramdisk_addr'],
               tags_addr=old_h['tags_addr'], page_size=old_h['page_size'],
               board_name='liquid-msm8974')
    verify, parts = parse_image(boot)
    require(verify['id_matches_payload'] and parts[0] == kernel and parts[3] == qcdt and
            gzip.decompress(parts[1]) == archive and boot.stat().st_size <= 16777216,
            'boot.img roundtrip verification failed')
    manifest = {
        'tag': tag, 'scope': 'Physical Linux 6.12 appended-DTB boot + partial Android 12 ARM32 userspace test',
        'boot_sha256': sha(boot.read_bytes()), 'kernel_sha256': sha(kernel),
        'dtb_sha256': sha(dtb), 'qcdt_sha256': sha(qcdt), 'config_sha256': sha(cfg),
        'cmdline': CMDLINE, 'kernel_addr': old_h['kernel_addr'],
        'ramdisk_addr': old_h['ramdisk_addr'], 'tags_addr': old_h['tags_addr'],
        'image_size': boot.stat().st_size, 'files': files,
        'raw_console_address': 0x7fa00000, 'raw_console_magic': 'LQ6D',
        'full_android_boot': False,
    }
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'out': str(out), 'boot': str(boot), 'size': boot.stat().st_size,
                      'tag': tag, 'kernel_end_offset': hex(end_off)}, indent=2))


if __name__ == '__main__':
    main()
