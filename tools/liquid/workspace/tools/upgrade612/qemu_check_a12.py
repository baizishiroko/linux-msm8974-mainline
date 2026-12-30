#!/usr/bin/env python3
import subprocess as sp
import tempfile
import time
from pathlib import Path

kernel = Path('/root/liquid-mainline/build-liquid/arch/arm/boot/zImage')
system = Path('/mnt/g/msm8974/out/liquid-a12-03/system-a12-liquid.raw.img')
out = Path(tempfile.mkdtemp(prefix='a12-qemu-check-'))
dtb = out / 'qemu.dtb'

args = ('console=ttyAMA0,115200 root=/dev/vda rootwait ro rootfstype=ext4 '
        'rootflags=noload init=/init loglevel=8 ignore_loglevel panic=1 '
        'androidboot.hardware=liquid_qemu selinux=1 enforcing=0')
cmd = [
    'qemu-system-arm', '-no-user-config', '-nodefaults', '-machine',
    'virt,highmem=off,gic-version=2', '-accel', 'tcg', '-cpu', 'cortex-a15',
    '-m', '1024M', '-smp', '2', '-nic', 'none', '-audio', 'none',
    '-display', 'none', '-monitor', 'none', '-serial', 'stdio', '-no-reboot',
    '-kernel', str(kernel), '-append', args,
    '-blockdev', f'driver=file,filename={system},node-name=img,read-only=on',
    '-blockdev', 'driver=raw,file=img,node-name=sys,read-only=on',
    '-device', 'virtio-blk-device,drive=sys',
]

dump = cmd.copy()
dump[dump.index('-machine') + 1] += f',dumpdtb={dtb}'
sp.run(dump, stdin=sp.DEVNULL, capture_output=True, timeout=20)

for node in ('/firmware', '/firmware/android', '/firmware/android/fstab',
             '/firmware/android/fstab/system'):
    if sp.run(['fdtget', '-p', str(dtb), node], capture_output=True).returncode:
        sp.run(['fdtput', '-c', str(dtb), node], check=True, capture_output=True)

props = {
    '/firmware/android': {'compatible': 'android,firmware'},
    '/firmware/android/fstab': {'compatible': 'android,fstab'},
    '/firmware/android/fstab/system': {
        'compatible': 'android,system', 'dev': '/dev/block/vda',
        'type': 'ext4', 'mnt_flags': 'ro,noload',
        'fsmgr_flags': 'wait,first_stage_mount',
    },
}
for node, kv in props.items():
    for k, v in kv.items():
        sp.run(['fdtput', '-t', 's', str(dtb), node, k, v], check=True, capture_output=True)

cmd += ['-dtb', str(dtb)]
t0 = time.time()
try:
    p = sp.run(cmd, stdin=sp.DEVNULL, capture_output=True, timeout=60)
    rc, serial = p.returncode, p.stdout
except sp.TimeoutExpired as e:
    rc, serial = 124, e.stdout or b''

(out / 'serial.log').write_bytes(serial)
text = serial.decode('utf-8', 'replace')
print('elapsed:', round(time.time() - t0, 1), 'rc:', rc, 'out:', out)
for k in [
    'init first stage started',
    'init second stage started',
    "Switching root to '/system'",
    'Opening SELinux policy',
    'Unable to open SELinux policy',
    'precompiled_sepolicy',
    'InitFatalReboot',
    'Kernel panic',
    'EXT4-fs error',
    'Failed to mount',
]:
    print(f'  {k}: {k in text}')
print('=== last 120 lines ===')
print('\n'.join(text.splitlines()[-120:]))
