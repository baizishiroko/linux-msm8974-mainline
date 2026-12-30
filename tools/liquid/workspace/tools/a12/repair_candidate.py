#!/usr/bin/env python3
"""Build and audit the system-only LIQUID A12 candidate; never access a device.
Run: unshare -m --propagation private python3 -B tools/a12/repair_candidate.py
"""
from pathlib import Path
import json
import os
import shutil
import tempfile

from prepare_candidate import (BASE, BASE_SHA, ARCHIVE_SHA, AUDIT, DEST, SIZE, fresh_copy,
                               digest, mounted, fsck, require)
from repair_liquid_offline import regular, metadata, active
from platform_policy import PLAT, EXT, reduce_policy, compile_strict, sha
from inventory import snapshot, inspect

PROPS = ('system/build.prop', 'system/system_ext/etc/build.prop', 'system/product/etc/build.prop')
CONFIG = {'ro.zygote': 'zygote32', 'ro.vndk.version': '30', 'ro.vndk.lite': 'true',
          'dalvik.vm.isa.arm.variant': 'krait', 'dalvik.vm.isa.arm.features': 'default'}
REQUIRED = {**CONFIG, 'ro.secure': '1', 'ro.adb.secure': '1', 'ro.debuggable': '0',
            'persist.sys.usb.config': 'none', 'ro.build.version.sdk': '31', 'ro.build.version.release': '12',
            'ro.treble.enabled': 'true', 'ro.system.product.cpu.abilist': 'armeabi-v7a,armeabi',
            'ro.system.product.cpu.abilist64': '', 'ro.apex.updatable': 'false'}
HOOKS = {'twrp': '/system/bin/twrp.sh', 'su': 'service sudaemon ', 'phh-remotectl': 'persist.adb.tcp.port 5555',
         'adbd': 'service adbd_system ', 'vndk': 'rw-system.sh', 'oplus-alert-slider': 'phhoplus-alert-slider',
         'mtk-sms-fwk-ready': 'mtk-sms-fwk-ready slot1',
         'android.hardware.biometrics.fingerprint@2.1-service.oplus': 'service fps_hal.oplus.compat ',
         'android.hardware.biometrics.fingerprint@2.1-service.oppo': 'service fps_hal.oppo.compat '}
REMOVE = {'system/xbin/su', 'system/etc/permissions/privapp-permissions-me.phh.treble.app.xml'}
REMOVE.update('system/bin/' + n for n in ('phh-su', 'phh-remotectl.sh', 'twrp.sh', 'rw-system.sh', 'phh-on-boot.sh',
                                          'phh-on-data.sh', 'phh-prop-handler.sh', 'phh-securize.sh', 'resetprop_phh', 'vndk-detect'))
for app, package in [('app', 'me.phh.superuser'), ('priv-app', 'TrebleApp')]:
    for suffix in (package + '.apk', 'oat/arm/' + package + '.odex', 'oat/arm/' + package + '.vdex'):
        REMOVE.add('system/' + app + '/' + package + '/' + suffix)


def edits(mnt):
    def read(name):
        return regular(mnt, name).read_text()
    changes = {}
    for index, name in enumerate(PROPS):
        old = read(name)
        require(active(old).count('ro.adb.secure=0') == (2, 1, 0)[index], 'unexpected auth property source')
        result = []
        for line in old.splitlines():
            if line in ('ro.adb.secure=0', '# GSI always disables adb authentication'):
                continue
            if line == 'ro.debuggable=1':
                line = 'ro.debuggable=0'
            if line == 'persist.sys.usb.config=adb':
                line = 'persist.sys.usb.config=none'
            result.append(line)
        if index == 0:
            result.extend(['# LIQUID ARM32, target vendor API 30 (separate compatibility gate)', 'ro.adb.secure=1'])
            result.extend(k+'='+v for k, v in CONFIG.items())
        new = '\n'.join(result)+'\n'
        if old != new:
            changes[name] = new.encode()
    for name, marker in HOOKS.items():
        path = 'system/etc/init/' + name + '.rc'
        require(marker in read(path), 'unexpected init hook: ' + path)
        changes[path] = b'# LIQUID: foreign device or privileged GSI action removed.\n'
    ext_rc = 'system/system_ext/etc/init/init.system_ext.rc'
    require('copy /data/vendor/adb/adb_keys' in read(ext_rc), 'unexpected system_ext init')
    changes[ext_rc] = b'# LIQUID: no emulator key or device-state imports.\n'
    usb = 'system/etc/init/hw/init.usb.rc'
    rc = read(usb)
    require(rc.count('service adbd /system/bin/adbd ') == 1, 'early adbd definition')
    changes[usb] = rc.replace('service adbd /system/bin/adbd ', 'service adbd /apex/com.android.adbd/bin/adbd ').encode()
    revised, policy_log = reduce_policy({n: regular(mnt, n).read_bytes() for n in (PLAT, EXT)})
    changes.update(revised)
    for n in (PLAT, EXT):
        mapping = Path(n).parent / 'mapping/31.0.cil'
        if n == PLAT:
            extra = regular(mnt, mapping.as_posix()).read_bytes()
        else:
            require(not os.path.lexists(mnt / mapping), 'unexpected system_ext mapping')
            extra = b''
        sidecar = n.replace('_sepolicy.cil', '_sepolicy_and_mapping.sha256')
        # A12 platform uses its own current mapping, not the API 30 vendor mapping.
        declared = read(sidecar).strip()
        old = sha(regular(mnt, n).read_bytes() + extra)
        policy_log.setdefault('input_mapping_hashes', {})[n] = {'declared': declared, 'computed': old, 'matched': old == declared}
        changes[sidecar] = (sha(revised[n] + extra) + '\n').encode()
    return changes, policy_log


def readback(mnt):
    props = {}
    for path in PROPS:
        for line in active(regular(mnt, path).read_text()):
            key, _, value = line.partition('=')
            if key in REQUIRED:
                props.setdefault(key, []).append(value)
    require(all(set(props.get(k, [])) == {v} for k, v in REQUIRED.items()), 'inconsistent boot properties')
    require(len(props['ro.adb.secure']) == 1 and len(props['ro.zygote']) == 1, 'ambiguous auth/zygote')
    require(os.readlink(mnt / 'system/bin/app_process') == 'app_process32' and not os.path.lexists(mnt / 'system/bin/app_process64'), 'wrong zygote')
    init = active(regular(mnt, 'system/etc/init/hw/init.rc').read_text())
    require('import /system/etc/init/hw/init.${ro.zygote}.rc' in init and
            'mount binder binder /dev/binderfs stats=global' in init, 'boot import/binderfs')
    require('service zygote /system/bin/app_process ' in regular(mnt, 'system/etc/init/hw/init.zygote32.rc').read_text(), 'zygote service')
    result = compile_strict(mnt)
    require(result.returncode == 0 and not result.stderr, 'platform policy: ' + result.stderr[:450])
    return props


def build():
    report_dir = AUDIT / 'system-02'
    AUDIT.mkdir(parents=True, exist_ok=True)
    require(not os.path.lexists(DEST) and not os.path.lexists(report_dir), 'refusing to overwrite existing results')
    with fresh_copy() as (image, mnt), tempfile.TemporaryDirectory(dir=AUDIT) as temp:
        report = Path(temp) / 'report'
        report.mkdir()
        with mounted(image, mnt, False):
            before = snapshot(mnt)
            changes, policy_log = edits(mnt)
            require(not changes.keys() & REMOVE, 'conflicting edits')
            expected = before.copy()
            for name in sorted(REMOVE):
                path = regular(mnt, name)
                require('security.selinux' in before[name]['xattrs'], 'missing original file label: ' + name)
                del expected[name]
                path.unlink()
            for name, content in changes.items():
                path = regular(mnt, name)
                old = metadata(path)
                require('security.selinux' in old[-1], 'missing original label: ' + name)
                with path.open('r+b') as f:
                    f.write(content)
                    f.truncate()
                    f.flush()
                    os.fsync(f.fileno())
                require(metadata(path) == old, 'metadata drift: ' + name)
                expected[name] = {**before[name], 'sha256': sha(content)}
        fsck(image)
        with mounted(image, mnt, True):
            actual = snapshot(mnt)
            require(expected == actual, 'unexpected file tree or metadata changes: ' + str([k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k)][:8]))
            props = readback(mnt)
            inventory = inspect(mnt, actual, report)
        # Only hash unmounted images; a writable mount changes the superblock on close.
        final = digest(image)
        require(image.stat().st_size == SIZE and digest(BASE) == BASE_SHA, 'size or source drift')
        (report / 'policy-delta.json').write_text(json.dumps(policy_log, indent=2) + '\n')
        data = {'scope': 'Android 12 system only; no device, vendor merge, Android boot or deployment',
                'deployment_approved': False, 'full_audit_passed': False, 'vendor_integrated': False,
                'archive_sha256': ARCHIVE_SHA, 'input_sha256': BASE_SHA, 'image': str(DEST / image.name),
                'candidate_sha256': final, 'bytes': SIZE, 'platform_only_secilc_exit': 0,
                'source_files': {n: digest(Path(__file__).parent/n) for n in ('prepare_candidate.py','repair_candidate.py','inventory.py','platform_policy.py')},
                'fsck_before_after': True, 'tree_and_metadata_readback': True, 'properties': props,
                'changed': {n: [before[n]['sha256'], actual[n]['sha256']] for n in changes},
                'removed': {n: before[n]['sha256'] for n in sorted(REMOVE)}, 'inventory': inventory}
        (report / 'liquid-a12-repair.json').write_text(json.dumps(data, indent=2) + '\n')
        DEST.mkdir(mode=0o700)
        image.chmod(0o400)
        image.rename(DEST / image.name)
        report.rename(report_dir)
        print('System only:', final, 'changed', len(changes), 'removed', len(REMOVE), 'files', inventory['regular_files'])


if __name__ == '__main__':
    build()
