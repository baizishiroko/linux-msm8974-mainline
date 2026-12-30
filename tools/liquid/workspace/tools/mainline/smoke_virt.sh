#!/usr/bin/env bash
# WSL: wsl.exe -u root -- bash tools/mainline/smoke_virt.sh [--build-only | --with-system [--run-toybox]]
# QEMU virt only, not the LIQUID DTB. Nothing is installed, flashed or mounted on the host.
set -eu
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
exec /usr/bin/python3 -I - "$@" <<'PY'
import gzip, hashlib, json, os, re, stat, struct, subprocess as sp, sys, tempfile, zlib
from pathlib import Path

ROOT = Path('/mnt/g/msm8974')
TOOLS = ROOT / 'tools/mainline'
WORK = Path('/root/liquid-mainline/virt-smoke')
AUDIT = ROOT / 'audit/liquid-mainline/virt-smoke'
BUILD = WORK.parent / 'build-liquid'
KERNEL = BUILD / 'arch/arm/boot/zImage'
SYSTEM = Path('/root/a12/liquid-a12-02/candidate.img')
CC = 'arm-linux-gnueabihf-gcc'
ARGS = sys.argv[1:]
if ARGS not in ([], ['--build-only'], ['--with-system'], ['--with-system', '--run-toybox']):
    sys.exit('usage: smoke_virt.sh [--build-only | --with-system [--run-toybox]]')
WITH_SYSTEM = '--with-system' in ARGS
TOYBOX = '--run-toybox' in ARGS


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def regular(path):
    # O_PATH never opens a device driver. Pin each component before resolving the next.
    fd = os.open('/', os.O_PATH | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            nxt = os.open(part, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0,
                f'not an independent root-owned regular file: {path}')
        return open(f'/proc/self/fd/{fd}', 'rb')
    finally:
        os.close(fd)


def check_zimage(data):
    magic, start, end = struct.unpack_from('<III', data, 0x24)
    require(magic == 0x016f2818 and end - start == len(data),
            'expected an exact ARM zImage without trailing DTB or other data')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compile_probe(out):
    cmd = [CC, '-static', '-Os', '-s', '-Wall', '-Wextra', '-Werror',
           '-o', str(out / 'init'), str(TOOLS / 'smoke_init.c')]
    sp.run(cmd, check=True, timeout=60)
    elf = (out / 'init').read_bytes()
    require(elf[:6] == b'\x7fELF\x01\x01' and elf[18:20] == b'\x28\x00', 'not ARM32 LE')
    return {'compile': cmd, 'compiler': sp.check_output([CC, '--version'], text=True).splitlines()[0],
            'probe_sha256': sha(elf), 'source_sha256': sha((TOOLS / 'smoke_init.c').read_bytes()),
            'launcher_sha256': sha((TOOLS / 'smoke_virt.sh').read_bytes())}


def check_config(kernel, config):
    # Check the embedded IKCONFIG, not only the possibly newer build-tree .config.
    for m in re.finditer(b'\x1f\x8b\x08', kernel):
        try:
            raw = zlib.decompress(kernel[m.start():], wbits=31)
        except zlib.error:
            continue
        pos = raw.find(b'IKCFG_ST\x1f\x8b\x08')
        if pos >= 0:
            require(zlib.decompress(raw[pos+8:], wbits=31) == config, 'IKCONFIG mismatch')
            break
    else:
        raise ValueError('missing IKCONFIG in gzip zImage')
    lines = set(config.decode().splitlines())
    features = ('ARCH_VIRT ARM_PSCI SERIAL_AMBA_PL011_CONSOLE BLK_DEV_INITRD RD_GZIP '
                'ANDROID_BINDER_IPC ANDROID_BINDERFS SECURITY_SELINUX SYSFS OF_KOBJ DEVTMPFS '
                'PROC_FS VIRTIO_MMIO VIRTIO_BLK EXT4_FS').split()
    needed = {'CONFIG_' + name + '=y' for name in features} | {
        'CONFIG_ANDROID_BINDER_DEVICES="binder,hwbinder,vndbinder"',
        'CONFIG_INITRAMFS_SOURCE=""', 'CONFIG_CMDLINE=""', '# CONFIG_MMC is not set',
        '# CONFIG_BLK_DEV_NBD is not set', '# CONFIG_SECURITY_SELINUX_DEVELOP is not set'}
    require(needed <= lines, f'missing or unsafe kernel options: {sorted(needed-lines)}')
    require(not any(re.match(r'CONFIG_MMC(?:_.*)?=[ym]$', l) for l in lines), 'MMC enabled')


# SHA-256 of the unmodified Squeak ARM32 files. No paths come from the image.
# The runtime APEX is already flattened in this build. Map its four real files
# directly into the RAM-only /system layout; do not traverse image symlinks.
RUNTIME = '/system/system_ext/apex/com.android.runtime/'
FILES = {
    '/system/bin/toybox': '53439a2cb3b954544830f11f343837b780e07f540e7de6d91aa0d07a1778457e',
    RUNTIME+'bin/linker': 'ee249445a1a0b50c93d583be7cd5e96df069efaf28af4d22894265b1bd03bc10',
    RUNTIME+'lib/bionic/libc.so': '20442d550acdda36bae527568ab704806cb2d98b66792ca5ec9961b3636c0081',
    RUNTIME+'lib/bionic/libm.so': '33bb8b994793c66511378523ec4aeb4207dc6ea31707e67ab5d0786931894382',
    RUNTIME+'lib/bionic/libdl.so': '7c2af9c8462b528193b693686b237d7358dec4fb2a593c4cec8f665b68a1dd21',
    '/system/lib/libcrypto.so': '94be988fbf3ebe2d514f0f9828125221d8b89e505a08616cdb48f3306b6d29bf',
    '/system/lib/libz.so': 'daf7afbdae4c39fb3878888c8f9175735ede7eb7863ed0faa35569912cd20543',
    '/system/lib/liblog.so': 'c82d758d4b20580a388afb92825b3f7a1b8b561636311cafa5b6aaa33d7d59c7',
    '/system/lib/libprocessgroup.so': 'f0d01b0b5731ef20b73bd6a292044fc3dca78692eadbc0b554f6d8a3e9ea2b66',
    '/system/lib/libselinux.so': '17d90b6602362b9865320cfece91f5fb063ad72414f51c9c1e1800c9a7454083',
    '/system/lib/libc++.so': 'ffd6866f8fd2522315fb2965f1620bb2fbde72a1abbaf91fa8e3dae84426c39f',
    '/system/lib/libbase.so': '07aa4729b3c8f4ea4ff37635023d25b2135aaddff5c1e97a93577aec75f0279a',
    '/system/lib/libcgrouprc.so': '113617f3c4258153f702747af7778e0ed65857773165fb9fc0e1f849c79adfb7',
    '/system/lib/libpcre2.so': '4fcfaf959debdac1ec634907001217d2d27874b9cebbf7dd460430356d7f625f',
    '/system/lib/libpackagelistparser.so': 'c6eae676e67e5bd50c92c379d1ddd8bca20b4c0b93e731dda4343745438f4ff2',
    '/system/lib/ld-android.so': '945479fff5fe493a6f359f1d9086e1ed48fcd481b0ebd34a0c5d4ea9d554ec09',
}


def initramfs(out, image_fd):
    entries = [f'file /init {out}/init 0755 0 0']
    if TOYBOX:
        entries += [f'dir /system{d} 0755 0 0' for d in ('', '/bin', '/lib')]
        for source, expected in FILES.items():
            data = sp.run(['debugfs', '-R', 'cat '+source, f'/proc/self/fd/{image_fd}'],
                          pass_fds=(image_fd,), capture_output=True, check=True, timeout=20).stdout
            require(sha(data) == expected, 'missing/changed Android binary: '+source)
            name = Path(source).name
            target = 'lib' if name.endswith('.so') else 'bin'
            (out/name).write_bytes(data)
            entries.append(f'file /system/{target}/{name} {out/name} 0555 0 0')
    # The kernel's default built-in archive supplies /dev/console; no host mknod.
    data = sp.check_output([BUILD/'usr/gen_init_cpio', '-t', '0', '-'],
                           input=('\n'.join(entries)+'\n').encode(), timeout=20)
    return gzip.compress(data, mtime=0)


def marker_checks(serial, rc):
    expected = ['machine=linux,dummy-virt probe=ARM32', 'kernel_enforcing=1 android_policy=not_loaded',
                'binderfs=mounted stats=global', 'binder=8', 'hwbinder=8', 'vndbinder=8',
                f'mmc=absent vda={int(WITH_SYSTEM)}']
    if WITH_SYSTEM:
        expected += ['vda=readonly ext4=ro,noload,nodev,nosuid,noexec,nosymfollow',
                     'android=12 sdk=31 abi=armeabi-v7a', 'toybox=ELF32-ARM-LE-ET_DYN']
    if TOYBOX:
        expected += ['toybox_wait_status=0 stdout_bytes=6', 'toybox_id_u=65534 no_new_privs=1']
    expected += ['PASS']
    text = serial.decode(errors='replace').replace('\r', '')
    marks = re.findall(r'^VIRT-SMOKE (.*)$', text, re.M)
    fault = re.search(r'Kernel panic|Oops:|BUG:|WARNING: CPU:|Call [Tt]race:|VIRT-SMOKE FAIL', text)
    poweroff = text.count('reboot: Power down') == 1 and text.rfind('reboot: Power down') > text.rfind('VIRT-SMOKE PASS')
    return dict(markers=marks, markers_ok=marks == expected, fault=fault and fault.group(),
                poweroff=poweroff, qemu_rc=rc, passed=rc == 0 and not fault and marks == expected and poweroff)


def digest(f):
    f.seek(0)
    value = hashlib.file_digest(f, 'sha256').hexdigest()
    f.seek(0)
    return value


def boot(out, audit, report, kernel, image):
    data = kernel.read()
    check_zimage(data)
    with regular(BUILD/'.config') as f:
        config = f.read()
    check_config(data, config)
    kernel.seek(0)
    report.update(kernel=str(KERNEL), kernel_sha256=sha(data), config_sha256=sha(config),
                  embedded_config_match=True, qemu=sp.check_output(['qemu-system-arm', '--version'],
                                                                   text=True).splitlines()[0])
    (audit/'kernel.config').write_bytes(config)
    fds = [kernel.fileno()]
    drive = []
    if image:
        require(os.pread(image.fileno(), 2, 1080) == b'\x53\xef', 'not a raw ext filesystem')
        report.update(system=str(SYSTEM), system_sha256=digest(image))
        st = os.fstat(image.fileno())
        require(st.st_size == 3 * 1024**3 and stat.S_IMODE(st.st_mode) == 0o400,
                'unexpected candidate length or permissions')
        require(report['system_sha256'] == 'ac19b92f71e2b15906a960d6f1ac1821bae87b95c81d129be63d1a7c007ff630',
                'not the audited system-02 candidate')
        fds.append(image.fileno())
        drive = ['-blockdev', f'driver=file,filename=/proc/self/fd/{image.fileno()},node-name=img,read-only=on',
                 '-blockdev', 'driver=raw,file=img,node-name=sys,read-only=on',
                 '-device', 'virtio-blk-device,drive=sys']
    ramdisk = initramfs(out, image.fileno() if image else None)
    (out/'initrd.gz').write_bytes(ramdisk)
    report.update(initrd_sha256=sha(ramdisk), android_files=FILES if TOYBOX else {})
    # SELinux development mode is disabled; this kernel ignores enforcing=.
    # The probe reads the actual kernel flag, not a command-line assertion.
    args = 'console=ttyAMA0,115200 rdinit=/init loglevel=7 panic=1'
    if ARGS:
        args += ' -- ' + ' '.join(ARGS)
    cmd = ['qemu-system-arm', '-no-user-config', '-nodefaults', '-machine', 'virt,highmem=off,gic-version=2',
           '-accel', 'tcg', '-cpu', 'cortex-a15', '-m', '768M', '-smp', '2', '-nic', 'none',
           '-audio', 'none', '-display', 'none', '-monitor', 'none', '-serial', 'stdio', '-no-reboot',
           '-sandbox', 'on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny',
           '-kernel', f'/proc/self/fd/{kernel.fileno()}', '-initrd', str(out/'initrd.gz'),
           '-append', args] + drive
    report.update(command=cmd, timeout_seconds=90)
    try:
        qemu = sp.run(cmd, stdin=sp.DEVNULL, pass_fds=fds, capture_output=True, timeout=90)
        rc, serial, err = qemu.returncode, qemu.stdout, qemu.stderr
    except sp.TimeoutExpired as exc:
        rc, serial, err = 124, exc.stdout or b'', exc.stderr or b''
    (audit/'serial.log').write_bytes(serial)
    (audit/'qemu.stderr').write_bytes(err)
    report.update(marker_checks(serial, rc), serial_sha256=sha(serial), stderr_sha256=sha(err))
    require(not err, 'QEMU wrote to stderr; inspect qemu.stderr')
    require(digest(kernel) == report['kernel_sha256'], 'kernel changed during smoke test')
    if image:
        report['system_after_sha256'] = digest(image)
        require(report['system_after_sha256'] == report['system_sha256'], 'image changed during test')
    require(report['passed'], 'guest proof incomplete; inspect serial.log')


def main():
    from contextlib import nullcontext
    require(os.geteuid() == 0, 'run in WSL as root')
    for directory in (WORK, AUDIT):
        require(directory.resolve() == directory, 'unsafe output location')
        directory.mkdir(parents=True, exist_ok=True)
    mode = 'build' if ARGS == ['--build-only'] else 'toybox' if TOYBOX else 'system' if WITH_SYSTEM else 'ram'
    audit = Path(tempfile.mkdtemp(dir=AUDIT, prefix=mode+'-'))
    print(audit, flush=True)
    report = dict(mode=mode, scope='QEMU ARM virt only; no LIQUID hardware or Android boot/policy proof',
                  device_operations=False, deployment_approved=False, passed=False)
    try:
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            os.environ['TMPDIR'] = tmp
            out = Path(tmp)
            report.update(compile_probe(out))
            if mode == 'build':
                (audit/'probe.arm32').write_bytes((out/'init').read_bytes())
                report.update(build_passed=True, passed=None)
            else:
                with regular(KERNEL) as kernel, (regular(SYSTEM) if WITH_SYSTEM else nullcontext()) as image:
                    boot(out, audit, report, kernel, image)
    except Exception as error:
        report.update(passed=False, error=str(error))
        raise
    finally:
        (audit/'result.json').write_text(json.dumps(report, indent=2)+'\n')
        print('mode:', mode, 'guest_passed:', report['passed'], 'markers:', report.get('markers', []))


main()
PY
