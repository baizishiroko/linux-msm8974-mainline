"""Build a separate, non-deployable Android 11 configuration candidate. No device I/O."""
from pathlib import Path
from contextlib import contextmanager
import csv
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'out/guarded-offline/lineage-base.raw.img'
REFERENCE = '84b4078b042420e96eb74322453c003456cc8ed225375515a2a12fd3d400ab97'
SIZE = 3221225472
# Matched Android 11 ARM32 donor: prop.default, API 30, flattened VNDK 30.
PROPS = {'ro.zygote': 'zygote32', 'ro.vndk.version': '30', 'ro.vndk.lite': 'true',
         'dalvik.vm.isa.arm.variant': 'krait', 'dalvik.vm.isa.arm.features': 'default'}
# These are GSI / foreign-board hooks, not the Android USB or APEX init files.
HOOKS = {
 'vendor/etc/init/vendor_flash_recovery.rc': 'start vendor_flash_recovery',
 'system/etc/init/twrp.rc': '/system/bin/twrp.sh',
 'system/etc/init/vndk.rc': '/system/bin/rw-system.sh',
 'system/etc/init/init.legacy-gsi.rc': 'init.vndk-${ro.vndk.version:-27}.rc',
 'system/etc/init/phh-remotectl.rc': 'persist.adb.tcp.port 5555',
 'system/etc/init/su.rc': 'service sudaemon ',
 'system/etc/init/adb_root.rc': 'service adb_root ',
 'system/etc/init/adbd.rc': 'service adbd_system ',
}
DEFAULT = 'system/etc/prop.default'
AUTH_FILES = (DEFAULT, 'system/build.prop', 'system/system_ext/build.prop')
FSTAB = 'vendor/etc/fstab.qcom'
INSTALL = 'vendor/bin/install-recovery.sh'
USB = 'system/etc/init/hw/init.usb.rc'
ADBD = '/apex/com.android.adbd/bin/adbd'


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def active(text):
    return [line.split('#', 1)[0].strip() for line in text.splitlines()
            if line.split('#', 1)[0].strip()]


def properties(text, primary):
    require(active(text).count('ro.adb.secure=0') == 1, 'unexpected ADB defaults')
    text, count = re.subn(r'^ro\.adb\.secure=0$', 'ro.adb.secure=1', text, flags=re.M)
    require(count == 1, 'duplicate ADB assignment')
    text = re.sub(r'^ro\.debuggable=1$', 'ro.debuggable=0', text, flags=re.M)
    if primary:
        require('ro.secure=1' in active(text) and 'ro.debuggable=0' in active(text), 'security defaults')
        require(not any(line.partition('=')[0] in PROPS for line in active(text)), 'unexpected boot override')
        text = text.rstrip('\n') + '\n' + ''.join(f'{k}={v}\n' for k,v in PROPS.items())
    return text


def trial_fstab(text):
    # The existing kernel's virtual mapping is still a separate mandatory gate.
    # Do not substitute any real device or create an automatic fallback.
    rows = [s.split() for s in active(text)]
    require(all(len(v) == 5 for v in rows), 'fstab columns')
    expected = {'/system':'system','/data':'userdata','/cache':'cache','/persist':'persist',
                '/firmware':'modem','/boot':'boot','/recovery':'recovery'}
    require(len(rows) == len(expected)+2 and len({v[1] for v in rows}) == len(rows), 'fstab count')
    entries = {v[1]: v for v in rows}
    prefix = '/dev/block/platform/msm_sdcc.1/by-name/'
    require(set(entries) == set(expected) | {'auto','none'}, 'unexpected mountpoint')
    for m, name in expected.items():
        require(entries[m][0] == prefix+name, 'unexpected device for '+m)
    require(entries['auto'][0] == '/devices/platform/xhci-hcd*' and entries['none'][:3] == ['/dev/block/zram0','none','swap'], 'other mounts')
    require(entries['/system'][2:] == ['ext4','ro,barrier=1,discard','wait,recoveryonly'], 'system flags')
    entries['/system'][3] = 'ro,barrier=1'
    for m in ('/data','/cache'):
        row = entries[m]
        require(row[2] == 'ext4' and row[4] == 'wait,check,formattable' and
                {'nodev','nosuid'} <= set(row[3].split(',')), 'data/cache flags')
        row[4] = 'wait,notrim'
    return '# Offline LIQUID candidate: requires validated kernel remapping; not for stock.\n' + ''.join(
        ' '.join(entries[x])+'\n' for x in ('/system','/data','/cache','none'))


def regular(mnt, name):
    p = mnt / name
    require(p.resolve(strict=True) == p and p.is_file() and p.stat().st_nlink == 1, 'not an isolated file: '+name)
    return p


def plan(mnt):
    def read(n):
        p = regular(mnt, n)
        require(0 < p.stat().st_size <= 128*1024, 'unexpected size: '+n)
        return p.read_text(encoding='utf-8')
    require('ro.vendor.build.version.sdk=30' in active(read('vendor/build.prop')), 'vendor version')
    require('ro.product.cpu.abilist64=' in active(read('system/build.prop')), 'ABI mismatch')
    require('import /system/etc/init/hw/init.${ro.zygote}.rc' in active(read('system/etc/init/hw/init.rc')), 'zygote import')
    require(any(x.startswith('service zygote /system/bin/app_process ') for x in active(read('system/etc/init/hw/init.zygote32.rc'))), 'zygote service')
    require(os.readlink(mnt/'system/bin/app_process') == 'app_process32' and not (mnt/'system/bin/app_process64').exists(), 'wrong runtime')
    for n in ('system/bin/app_process32','system/system_ext/apex/com.android.adbd/bin/adbd','vendor/bin/vndservicemanager'):
        p = regular(mnt,n)
        with p.open('rb') as s: header=s.read(20)
        require(p.stat().st_mode & 0o111 and header[:6] == b'\x7fELF\x01\x01' and header[18:20] == b'\x28\x00', 'not ARM32: '+n)
    require(not os.path.lexists(mnt/'system/bin/adbd'), 'unexpected legacy adbd')
    apex = active(read('system/system_ext/apex/com.android.adbd/etc/init.rc'))
    require('override' in apex and any(x.startswith('service adbd '+ADBD+' ') for x in apex), 'APEX adbd')
    require((mnt/'system/system_ext/apex/com.android.vndk.current/apex_manifest.pb').is_file(), 'VNDK APEX missing')
    changes = {name:properties(read(name),name==DEFAULT) for name in AUTH_FILES}
    changes[FSTAB] = trial_fstab(read(FSTAB))
    for n, marker in HOOKS.items():
        require(any(marker in line for line in active(read(n))), 'unexpected hook: '+n)
        changes[n] = '# LIQUID: incompatible automatic action omitted for this offline image.\n'
    install = read(INSTALL)
    require('applypatch' in install and '/by-name/recovery' in install and '/by-name/boot' in install, 'recovery writer mismatch')
    changes[INSTALL] = '#!/system/bin/sh\n# No recovery updates on LIQUID.\nexit 1\n'
    usb = read(USB)
    require(usb.count('service adbd /system/bin/adbd ') == 1, 'unknown early adbd service')
    changes[USB] = usb.replace('service adbd /system/bin/adbd ', 'service adbd '+ADBD+' ')
    return changes


def metadata(p):
    s=p.stat()
    return (s.st_ino,s.st_uid,s.st_gid,s.st_mode,s.st_nlink,
            {key:os.getxattr(p,key) for key in os.listxattr(p)})


@contextmanager
def mounted(image, where, readonly):
    require(not os.path.ismount(where) and not any(where.iterdir()), 'working mount occupied')
    opts = ('ro,noload' if readonly else 'rw') + ',loop,nosuid,nodev,noexec'
    sp.run(['mount','-t','ext4','-o',opts,image,where],check=True)
    try:
        flags=sp.check_output(['findmnt','-nr','-M',where,'-o','OPTIONS'],text=True).strip().split(',')
        require({'nosuid','nodev','noexec'} <= set(flags) and ('ro' if readonly else 'rw') in flags, 'unexpected mount')
        yield
    finally:
        sp.run(['umount',where],check=True)


def fsck(image):
    sp.run(['e2fsck','-fn',image],check=True,timeout=300)


def build():
    require(sys.flags.optimize == 0 and os.geteuid()==0 and len(sys.argv)==1, 'run with unshare -m --propagation private python3 -B tools/repair_liquid_offline.py')
    require(os.readlink('/proc/self/ns/mnt') != os.readlink('/proc/1/ns/mnt'), 'private mount namespace required')
    require(sp.check_output(['findmnt','-n','-o','PROPAGATION','-T','/'],text=True).strip() == 'private','mount propagation must be private')
    dest = ROOT/'out/liquid-a11-offline-01'
    audit = ROOT/'audit/liquid-a11-offline-01'
    for path in (dest, audit):
        require(path.resolve()==path and not os.path.lexists(path), 'will not overwrite '+str(path))
    require(BASE.resolve()==BASE and BASE.is_file() and BASE.stat().st_size==SIZE, 'baseline file')
    require(shutil.disk_usage(dest.parent).free>SIZE+128*1024**2 and shutil.disk_usage('/root').free>SIZE+128*1024**2,'insufficient space')
    with (ROOT/'out/liquid-audit-20261228-0042/image-inventory.csv').open(encoding='utf-8-sig') as f:
        expected, = [x for x in csv.DictReader(f) if x['path']=='out/system-lineage18-liquid.raw.img']
    require(int(expected['bytes'])==SIZE and expected['sha256'].lower()==REFERENCE,'reference mismatch')
    # Only a new private regular-file copy can ever be mounted for writes.
    with tempfile.TemporaryDirectory(prefix='liquid_a11_',dir='/root') as work:
        work=Path(work);mnt=work/'fs';mnt.mkdir();image=work/'candidate.img';source_stat=BASE.stat();h=hashlib.sha256()
        with BASE.open('rb') as inp, image.open('xb') as out:
            while chunk:=inp.read(8*1024*1024):
                h.update(chunk);out.write(chunk)
        require(h.hexdigest()==REFERENCE and digest(image)==REFERENCE and BASE.stat().st_mtime_ns==source_stat.st_mtime_ns,'baseline mismatch')
        print('Verified immutable baseline and independent copy',flush=True)
        fsck(image)
        with mounted(image,mnt,False):
            changes=plan(mnt); old={};report={}
            for n,content in changes.items():
                p=regular(mnt,n);old[n]=metadata(p)
                require('security.selinux' in old[n][-1], 'missing original label: '+n)
                report[n]={'before':digest(p),'after':hashlib.sha256(content.encode()).hexdigest()}
            for n,content in changes.items():
                p=regular(mnt,n)
                with p.open('r+b') as f:
                    f.write(content.encode());f.truncate();f.flush();os.fsync(f.fileno())
                require(metadata(p)==old[n], 'metadata changed: '+n)
        fsck(image)
        with mounted(image,mnt,True):
            for n in report:
                p=regular(mnt,n);require(metadata(p)==old[n] and digest(p)==report[n]['after'], 'readback mismatch: '+n)
            sp.run([sys.executable,'-B',ROOT/'audit/inspect_android.py',mnt,audit],check=True,timeout=480)
        result=json.loads((audit/'android.json').read_text())
        props=result['static_properties']
        require(all(props[k]==v for k,v in {**PROPS,'ro.secure':'1','ro.adb.secure':'1','ro.debuggable':'0'}.items()),'effective property mismatch')
        require(result['flattened_apex']==24 and result['elf']['count']==2206 and result['/apex/com.android.adbd/bin/adbd'] and result['/system/bin/app_process32'],'runtime inventory drift')
        with (audit/'services.csv').open() as f: services=list(csv.DictReader(f))
        adb=[x for x in services if x['service']=='adbd']
        require(len(adb)==2 and all(x['executable']==ADBD and x['found_with_apex']=='True' for x in adb),'adbd declarations')
        require(not any(x['service'] in {'sudaemon','vendor_flash_recovery','phh-remotectl','adb_root','adbd_system','phh_on_boot'} for x in services),'unsafe service')
        with (audit/'review.csv').open() as f:
            forbidden=[x for x in csv.DictReader(f) if x['file'].endswith('.rc') and re.search(r'install-recovery|flash_recovery|rw-system\.sh|twrp\.sh|adb\.tcp\.port|phh-su|sudaemon',x['directive'])]
        require(not forbidden,'unsafe rc entry remains')
        require(image.stat().st_size==SIZE and BASE.stat().st_mtime_ns==source_stat.st_mtime_ns,'image size or original changed')
        goal=digest(image); require(goal!=REFERENCE,'unchanged candidate');dest.mkdir();partial=dest/'system.raw.partial';final=dest/'system.raw.img'
        with image.open('rb') as inp,partial.open('xb') as out:
            shutil.copyfileobj(inp,out,8*1024*1024);out.flush();os.fsync(out.fileno())
        require(digest(partial)==goal,'published image mismatch');partial.rename(final)
        details={'scope':'offline system only, not a deployment or boot test','deployment_approved':False,'input_sha256':REFERENCE,'output_sha256':goal,'bytes':SIZE,'changes':report,'metadata_verified':True,'fsck_before_after':True,'strict_policy_exit':result['selinux']['strict_compile_exit'],'unresolved_elf_by_name':result['elf']['missing_by_name'],'service_path_absent':result['service_path_absent'],'block_mapping_physically_verified':False}
        with (audit/'repair.json').open('x') as f:json.dump(details,f,indent=2);f.write('\n')
        print('Offline candidate only:',final.name,goal,'files',len(report),'strict policy exit',details['strict_policy_exit'],'ELF review',details['unresolved_elf_by_name'],flush=True)


if __name__=='__main__':
    build()
