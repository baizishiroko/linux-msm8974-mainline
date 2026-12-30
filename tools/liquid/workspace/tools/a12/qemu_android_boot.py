"""Attempt the real Android /init from the pinned, read-only system-02 image.
Diagnostic only: vendor is absent and QEMU virt does not emulate LIQUID.
No injected init, success properties, shell services or permissive policy.
"""
from contextlib import ExitStack
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess as sp
import tempfile

ROOT = Path('/mnt/g/msm8974')
BUILD = Path('/root/liquid-mainline/build-liquid')
INPUTS = {
    'kernel': (BUILD/'arch/arm/boot/zImage', 'e1409305d9573eb217c54b4b671ceccecc1d39fdcb4cd447e176569f7128debb'),
    'config': (BUILD/'.config', 'cbd3fa13fb808408b9e019f511eaa7bb6b15a9ff5fe7da7650290644ed1e4101'),
    'system': (Path('/root/a12/liquid-a12-02/candidate.img'), 'ac19b92f71e2b15906a960d6f1ac1821bae87b95c81d129be63d1a7c007ff630'),
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def regular(path):
    fd = os.open('/', os.O_PATH | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            nxt = os.open(component, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0, 'unsafe input')
        return open(f'/proc/self/fd/{fd}', 'rb')
    finally:
        os.close(fd)


def digest(stream):
    stream.seek(0)
    result = hashlib.file_digest(stream, 'sha256').hexdigest()
    stream.seek(0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dt-fstab', action='store_true',
                        help='supply a QEMU-only DT fstab for the read-only virtio system disk')
    options = parser.parse_args()
    require(os.geteuid() == 0, 'WSL root required')
    audit = ROOT/'audit/liquid-a12/android-boot'
    require(audit.resolve() == audit, 'redirected report directory')
    audit.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=audit, prefix='attempt-'))
    result = {'scope': __doc__, 'full_android_boot_passed': False, 'full_audit_passed': False,
              'deployment_approved': False, 'device_operations': False, 'inputs': {},
              'source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'qemu_dt_fstab': options.dt_fstab}
    try:
        with ExitStack() as stack:
            files = {k: stack.enter_context(regular(p)) for k, (p, _) in INPUTS.items()}
            for name, file in files.items():
                actual = digest(file)
                require(actual == INPUTS[name][1], 'changed input: '+name)
                result['inputs'][name] = {'path': str(INPUTS[name][0]), 'sha256': actual}
            data = files['kernel'].read()
            magic, start, end = struct.unpack_from('<III', data, 0x24)
            require(magic == 0x016F2818 and end-start == len(data), 'invalid or appended zImage')
            files['kernel'].seek(0)
            require(os.fstat(files['system'].fileno()).st_size == 3*1024**3 and
                    stat.S_IMODE(os.fstat(files['system'].fileno()).st_mode) == 0o400, 'system size/mode')
            args = ('console=ttyAMA0,115200 root=/dev/vda rootwait ro rootfstype=ext4 '
                    'rootflags=noload init=/init loglevel=7 panic=1 '
                    'androidboot.hardware=liquid_qemu androidboot.selinux=enforcing')
            cmd = ['qemu-system-arm', '-no-user-config', '-nodefaults', '-machine',
                   'virt,highmem=off,gic-version=2', '-accel', 'tcg', '-cpu', 'cortex-a15',
                   '-m', '1024M', '-smp', '2', '-nic', 'none', '-audio', 'none',
                   '-display', 'none', '-monitor', 'none', '-serial', 'stdio', '-no-reboot',
                   '-sandbox', 'on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny',
                   '-kernel', f'/proc/self/fd/{files["kernel"].fileno()}', '-append', args,
                   '-blockdev', f'driver=file,filename=/proc/self/fd/{files["system"].fileno()},node-name=img,read-only=on',
                   '-blockdev', 'driver=raw,file=img,node-name=sys,read-only=on',
                   '-device', 'virtio-blk-device,drive=sys']
            if options.dt_fstab:
                # Derive the virtual hardware tree from this exact machine and
                # device list. This tree must never be used on physical LIQUID.
                dtb = out/'qemu-virt-only.dtb'
                dump = cmd.copy()
                ix = dump.index('-machine')+1
                dump[ix] += ',dumpdtb='+str(dtb)
                proc = sp.run(dump, stdin=sp.DEVNULL,
                              pass_fds=tuple(f.fileno() for f in files.values()),
                              capture_output=True, timeout=20)
                require(proc.returncode == 0 and dtb.is_file(), 'virtual DT generation failed')
                (out/'dtb-generation.stderr').write_bytes(proc.stderr)
                for node in ('/firmware', '/firmware/android', '/firmware/android/fstab',
                             '/firmware/android/fstab/system'):
                    exists = sp.run(['fdtget', '-p', dtb, node], capture_output=True, timeout=10)
                    if exists.returncode:
                        sp.run(['fdtput', '-c', dtb, node], check=True, capture_output=True, timeout=10)
                properties = {
                    '/firmware/android': {'compatible': 'android,firmware'},
                    '/firmware/android/fstab': {'compatible': 'android,fstab'},
                    '/firmware/android/fstab/system': {
                        'compatible': 'android,system', 'dev': '/dev/block/vda',
                        'type': 'ext4', 'mnt_flags': 'ro,noload',
                        'fsmgr_flags': 'wait,first_stage_mount'},
                }
                for node, entries in properties.items():
                    for key, value in entries.items():
                        sp.run(['fdtput', '-t', 's', dtb, node, key, value],
                               check=True, capture_output=True, timeout=10)
                        actual = sp.check_output(['fdtget', '-t', 's', dtb, node, key],
                                                 text=True, timeout=10).strip()
                        require(actual == value, 'DT fstab readback failed')
                cmd += ['-dtb', str(dtb)]
                result['virtual_dtb'] = {'sha256': hashlib.sha256(dtb.read_bytes()).hexdigest(),
                                         'properties': properties, 'physical_device_compatible': False}
            result.update(command=cmd, timeout_seconds=60,
                          qemu=sp.check_output(['qemu-system-arm', '--version'], text=True).splitlines()[0])
            try:
                process = sp.run(cmd, stdin=sp.DEVNULL, pass_fds=tuple(f.fileno() for f in files.values()),
                                 capture_output=True, timeout=60)
                rc, serial, err = process.returncode, process.stdout, process.stderr
            except sp.TimeoutExpired as exc:
                rc, serial, err = 124, exc.stdout or b'', exc.stderr or b''
            (out/'serial.log').write_bytes(serial)
            (out/'qemu.stderr').write_bytes(err)
            text = serial.decode(errors='replace')
            result.update(qemu_rc=rc, serial_sha256=hashlib.sha256(serial).hexdigest(),
                          stderr_sha256=hashlib.sha256(err).hexdigest(),
                          android_init_first_stage_observed='init first stage started' in text,
                          android_init_second_stage_observed='init second stage started' in text,
                          system_root_switch_observed="Switching root to '/system'" in text,
                          selinux_setup_observed='Opening SELinux policy' in text,
                          selinux_policy_open_failed='Unable to open SELinux policy' in text,
                          init_fatal_reboot_observed='InitFatalReboot' in text,
                          kernel_panic_observed='Kernel panic' in text)
            result['input_hashes_unchanged'] = all(digest(file) == INPUTS[name][1] for name, file in files.items())
            require(result['input_hashes_unchanged'], 'input drift during boot')
            # A partial boot or QEMU exit 0 never becomes Android acceptance.
            result['status'] = 'DIAGNOSTIC_ONLY_FULL_BOOT_UNVERIFIED'
    except Exception as exc:
        result.update(status='HOST_OR_PREFLIGHT_ERROR', error=str(exc))
        raise
    finally:
        (out/'result.json').write_text(json.dumps(result, indent=2)+chr(10))
        print(out, flush=True)
        print(result.get('status'), 'first_stage=', result.get('android_init_first_stage_observed'),
              'second_stage=', result.get('android_init_second_stage_observed'), flush=True)


if __name__ == '__main__':
    main()
