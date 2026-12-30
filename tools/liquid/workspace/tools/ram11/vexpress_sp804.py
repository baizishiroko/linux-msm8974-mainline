"""VExpress-only regression test. No physical devices, networking, disks or RNG overrides.

With guest-14's build available, run in WSL with:
unshare -m --propagation private python3 -B tools/ram11/vexpress_sp804.py
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import tempfile

import vexpress_guest as g
import guest_binder as gb
import vexpress_timer as vt
from test_board import console_markers

REPORT = g.AUDIT / 'guest-15'
BUILD = g.WORK / 'sp804-build'
CFG = BUILD / '.config'
Z = REPORT / 'vexpress-only.zImage'
check = g.check


def controls():
    gb.check_guest()
    gb.verify_config()
    check(g.sha(Path(vt.__file__)) == '0ab202347cc5e4339444216c567c939aeedb3aab9e2623e787c64a889afe96ee', 'timer overlay changed')
    check(g.sha(Path(gb.__file__)) == '704e9ab93c402f4582d51465b6b3dfe59d561d81a09e83175969e208cb466715', 'guest control changed')
    check(g.sha(g.ROOT/'tools/ram11/init.c') == '28c3c986759123384d20f177142acb59b8f5c908dc6f36c8a37de668baf70235', 'probe source changed')
    check(g.sha(vt.BUILD/'.config') == '39a1edfa4a32db9be63ac34e5a9a0d73205710e5623c9bf3ff5a8090da93cda2', 'reference config')
    prev = json.loads((vt.REPORT/'first.json').read_text())
    check(prev['ramdisk']==g.sha(g.RD) and 'entropy=timeout' in prev['markers'] and not prev['service_probe_pass'], 'unverified control')
    check(REPORT.resolve()==REPORT and BUILD.resolve()==BUILD,'output path')


def config_check():
    def opts(path):
        return {line for line in path.read_text().splitlines() if line.startswith('CONFIG_')}
    before, after = opts(vt.BUILD/'.config'), opts(CFG)
    diff = before ^ after
    check('CONFIG_LOCAL_TIMERS=y' in before and 'CONFIG_LOCAL_TIMERS=y' not in after and 'CONFIG_HAVE_ARM_TWD=y' not in after, 'SP804 was not selected')
    check(diff <= {'CONFIG_LOCAL_TIMERS=y','CONFIG_HAVE_ARM_TWD=y','CONFIG_GENERIC_CLOCKEVENTS_BROADCAST=y'}, 'other config changes: '+repr(sorted(diff)))
    check({'CONFIG_ARM_TIMER_SP804=y','CONFIG_BLK_DEV_RAM=y','CONFIG_HZ=1000','CONFIG_SECURITY_SELINUX=y','CONFIG_DEFAULT_SECURITY_SELINUX=y','CONFIG_ANDROID_BINDER_IPC=y'} <= after,'guest prerequisites')
    check(not any(re.match(r'CONFIG_(?:MMC|MMC_.*|USB_STORAGE|MODULES|NETDEVICES|ANDROID_BINDER_IPC_32BIT|SCSI|MTD|ARCH_MSM)=[ym]$',x) for x in after),'physical interface in guest')
    return sorted(diff)


def build():
    controls()
    check(os.geteuid()==0 and os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt') and sp.check_output(['findmnt','-no','PROPAGATION','-T','/'],text=True).strip()=='private','private guest namespace required')
    check(not (g.SRC/'.config').exists() and not (g.SRC/'include/config').exists(),'in-tree build')
    check(not os.path.lexists(REPORT) and not os.path.lexists(BUILD),'existing results')
    REPORT.mkdir(); BUILD.mkdir(); shutil.copyfile(vt.BUILD/'.config',CFG)
    sp.run([g.SRC/'scripts/config','--file',CFG,'--disable','LOCAL_TIMERS'],check=True)
    make=['make','-C',str(g.SRC),'O='+str(BUILD),'ARCH=arm','CROSS_COMPILE='+g.CROSS,'CC='+g.CROSS+'gcc','KCFLAGS=-I'+str(g.WORK/'include'),'KAFLAGS=-I'+str(g.WORK/'include'),'CFLAGS_pid.o=-include linux/proc_fs.h','CONFIG_NO_ERROR_ON_MISMATCH=']
    def invoke(extra,log):
        with (REPORT/log).open('xb') as fd:
            rc=sp.run(make+extra,input=b'\n'*512,timeout=600,stdout=fd,stderr=sp.STDOUT).returncode
        if rc:
            print([s[:175] for s in (REPORT/log).read_text(errors='replace').splitlines() if re.search(r'error:|undefined reference|No rule to make',s)][:10]);raise RuntimeError(log)
    invoke(['oldconfig'],'config.log');print('guest timer delta:',config_check(),flush=True)
    with tempfile.TemporaryDirectory(dir=g.WORK,prefix='sp804-') as folder:
        active=[]
        try:
            for rel,_,text in vt.guest_overlays():
                check(rel in g.PIN and rel not in ('drivers/char/random.c','drivers/staging/android/binder.c'),'non-platform overlay')
                path=Path(folder)/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(text.encode('latin1'))
                sp.run(['mount','--bind',path,g.SRC/rel],check=True);active.append(g.SRC/rel)
            invoke(['-j8','zImage'],'build.log')
        finally:
            for path in reversed(active):sp.run(['umount',path],check=True)
    controls();diff=config_check()
    syms=(BUILD/'System.map').read_text()
    check(all(re.search(' '+name+'$',syms,re.M) for name in ['binder_ioctl','sys_getrandom','brd_init','v2m_read_counter','register_current_timer_delay']), 'missing symbols')
    check(not re.search(r' (mmc_rescan|mmc_start_host|mmc_blk_probe|sdhci_msm_probe|liquid_trial_layout)$',syms,re.M),'storage symbols')
    mod=sp.run(['scripts/mod/modpost','-E','-o','/dev/null','vmlinux.o'],cwd=BUILD,capture_output=True,timeout=60)
    check(mod.returncode==0 and not re.search(rb'(^ERROR:|section mismatch)',mod.stdout+mod.stderr,re.M|re.I),'modpost')
    shutil.copyfile(BUILD/'arch/arm/boot/zImage',Z);shutil.copyfile(CFG,REPORT/'guest.config')
    meta=dict(platform='QEMU VExpress only',kernel=g.sha(Z),config=g.sha(CFG),control_delta=diff,modpost=0,ramdisk=g.sha(g.RD),hardware=False,driver_and_random_unchanged=True)
    with (REPORT/'build.json').open('x') as stream:json.dump(meta,stream,indent=2)
    print(meta,flush=True)


def ramdisk(wait_ms):
    if wait_ms==5000:return g.RD.read_bytes(), '491873'
    # Test an extended wait independently. Keep the production deadline, all
    # permissions, kernel readiness requirement, and device ramdisk unchanged.
    check(wait_ms==18000,'unexpected wait');tag='A15018'
    code=(g.ROOT/'tools/ram11/init.c').read_text()
    for old,new in [('start < 40000 ? start + 5000 : 45000','start < 27000 ? start + 18000 : 45000'),('attempt < 101','attempt < 361'),('attempt == 100','attempt == 360')]:
        check(code.count(old)==1,'wait expression drift');code=code.replace(old,new)
    cc,=Path('/usr/bin').glob('arm-linux-*-gcc')
    with os.fdopen(os.memfd_create('guest-init',0),'w+b') as f:
        sp.run([cc,'-static','-Os','-s','-Wall','-Wextra','-Werror','-DRUN_TAG="'+tag+'"','-x','c','-','-o','/proc/self/fd/'+str(f.fileno())],pass_fds=(f.fileno(),),input=code.encode(),check=True,timeout=40)
        f.seek(0);pid=f.read()
    data=gzip.decompress(g.RD.read_bytes());pos=0;result=bytearray();replaced=0
    while True:
        head=bytearray(data[pos:pos+110]);check(head[:6]==b'070701','cpio header');size=int(head[54:62],16);n=int(head[94:102],16);name=data[pos+110:pos+109+n].decode().removeprefix('./');first=(pos+110+n+3)&~3;body=data[first:first+size]
        if name=='init':
            check(hashlib.sha256(body).hexdigest()=='46a86d774706aaaba2182b0388a4a92f9af2b48e04cd1c39883c0824fd6d887f','old init mismatch')
            body=pid;head[54:62]=('%08x'%len(body)).encode();replaced+=1
        result.extend(head);result.extend(data[pos+110:first]);result.extend(body);result.extend(b'\0'*(-len(result)%4));pos=(first+size+3)&~3
        if name=='TRAILER!!!':break
    check(replaced==1 and not any(data[pos:]),'bad cpio');result.extend(b'\0'*(-len(result)%512))
    return gzip.compress(result,mtime=0),tag


def run(label,wait_ms,cpus=2):
    controls();config_check();meta=json.loads((REPORT/'build.json').read_text());check(g.sha(Z)==meta['kernel'] and g.sha(CFG)==meta['config'] and g.sha(g.RD)==meta['ramdisk'] and meta['modpost']==0,'input drift')
    check(cpus in (1,2,4) and re.fullmatch('[a-z0-9-]+',label),'guest parameters');target=REPORT/(label+'.json');check(not target.exists(),'existing test')
    data,tag=ramdisk(wait_ms)
    with os.fdopen(os.memfd_create('guest-only-initrd',0),'w+b') as fd:
        fd.write(data);fd.flush();fd.seek(0)
        args=['qemu-system-arm','-machine','vexpress-a9','-cpu','cortex-a9','-m','512M','-smp',str(cpus),'-accel','tcg','-nic','none','-audio','none','-display','none','-monitor','none','-serial','stdio','-no-reboot','-kernel',str(Z),'-initrd','/proc/self/fd/'+str(fd.fileno()),'-append','console=ttyAMA0,115200 rdinit=/init loglevel=7 panic=3 enforcing=1']
        try:
            p=sp.run(args,capture_output=True,stdin=sp.DEVNULL,pass_fds=(fd.fileno(),),timeout=80);raw=p.stdout;rc=p.returncode
        except sp.TimeoutExpired as exc:raw=exc.stdout or b'';rc=124
    text=raw.decode(errors='replace').replace('\r','');marks=console_markers(text,tag);panic=any(t in text for t in ('Kernel panic','kernel BUG','Oops:'));required=['begin','selinuxfs=1','binder=8 hw=8 vnd=8','sh=1 status=0','toybox=1 status=0','binder_metadata=1','urandom_metadata=1','enforcing=yes','service=1 status=0','done=003F','return=bootloader']
    passed=rc==0 and not panic and all(marks.count(x)==1 for x in required) and any(x in marks for x in ('entropy=delayed','entropy=ready')) and not any(x.startswith(('manager_exit','manager_signal','manager_status','storage=unexpected')) for x in marks)
    record=dict(scope='QEMU guest only. No Android policy loaded by the probe; no device or physical rollback test.',cpus=cpus,wait_ms=wait_ms,tag=tag,kernel=meta['kernel'],ramdisk=hashlib.sha256(data).hexdigest(),probe_unchanged=data==g.RD.read_bytes(),guest_exit=rc,markers=marks,panic_or_oops=panic,service_probe_pass=passed,hardware=False,deployment_approved=False)
    with target.open('x') as stream:json.dump(record,stream,indent=2);stream.write('\n')
    print(label,rc,marks,'pass',passed,flush=True);return record


if __name__=='__main__':
    build();first=run('control',5000)
    if not first['service_probe_pass'] and 'entropy=timeout' in first['markers'] and not first['panic_or_oops']:
        first=run('extended',18000)
    check(first['service_probe_pass'],'inspect guest-only failure')
