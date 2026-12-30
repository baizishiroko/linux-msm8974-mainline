"""VM-only: register the V2M 24 MHz clock as the ARM delay timer.

Build with unshare -m --propagation private python3 -B tools/ram11/vexpress_timer.py.
No modifications to device images, target checks, RNG, Binder or Android applications.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile

import guest_binder as gb
import vexpress_guest as g

check = g.check
REPORT = g.AUDIT / 'guest-14'
BUILD = g.WORK / 'timer-build'
CLOCK = 'arch/arm/plat-versatile/sched-clock.c'


def guest_overlays():
    for name, before, text in g.overlays():
        if name == CLOCK:
            old = 'void __init versatile_sched_clock_init(void __iomem *reg, unsigned long rate)'
            new = '''#include <asm/delay.h>

static unsigned long notrace v2m_read_counter(void)
{
    return readl_relaxed(ctr);
}

static struct delay_timer v2m_delay = {
    .read_current_timer = v2m_read_counter,
};

''' + old
            check(text.count(old) == 1 and text.count('ctr = reg;') == 1, 'guest timer source changed')
            text = text.replace(old,new).replace('ctr = reg;', 'ctr = reg;\n\tv2m_delay.freq = rate;\n\tregister_current_timer_delay(&v2m_delay);')
        yield name, before, text


def build():
    gb.check_guest(); gb.verify_config()
    check(g.sha(Path(gb.__file__)) == '704e9ab93c402f4582d51465b6b3dfe59d561d81a09e83175969e208cb466715', 'guest harness drift')
    check(g.sha(gb.CONFIG)=='dee49520150da15d286d2efc6c856be273b0d1e2887fb57c90b358130702a095', 'unrecognized control config')
    check(os.geteuid()==0 and os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt') and sp.check_output(['findmnt','-no','PROPAGATION','-T','/'],text=True).strip()=='private','private namespace only')
    check(all(p.resolve()==p and not os.path.lexists(p) for p in (REPORT,BUILD)), 'preserve existing results')
    overlays = list(guest_overlays())
    check(any(n==CLOCK and 'register_current_timer_delay(&v2m_delay);' in text for n,_,text in overlays),'timer missing')
    check(not any(n.startswith(('security/', 'drivers/char/', 'drivers/staging/android/')) for n,_,_ in overlays),'driver change')
    REPORT.mkdir();BUILD.mkdir();cfg=BUILD/'.config';shutil.copyfile(gb.CONFIG,cfg)
    sp.run([g.SRC/'scripts/config','--file',cfg,'--disable','HZ_250','--enable','HZ_1000','--set-val','HZ','1000'],check=True)
    argv=['make','-C',str(g.SRC),'O='+str(BUILD),'ARCH=arm','CROSS_COMPILE='+g.CROSS,'CC='+g.CROSS+'gcc','KCFLAGS=-I'+str(g.WORK/'include'),'KAFLAGS=-I'+str(g.WORK/'include'),'CFLAGS_pid.o=-include linux/proc_fs.h','CONFIG_NO_ERROR_ON_MISMATCH=']
    def invoke(options,name):
        with (REPORT/name).open('xb') as f:
            done=sp.run(argv+options,input=b'\n'*512,stdout=f,stderr=sp.STDOUT,timeout=600)
        if done.returncode:
            lines=(REPORT/name).read_text(errors='replace').splitlines()
            print([line[:190] for line in lines if re.search('error:|undefined reference|No rule|multiple definition',line)][:12],lines[-4:]);raise RuntimeError('guest make')
    invoke(['oldconfig'],'configure.log')
    lines=cfg.read_text().splitlines()
    check('CONFIG_HZ=1000' in lines,'timer frequency')
    def option_set(p):return {l for l in p.read_text().splitlines() if l.startswith('CONFIG_') and not l.startswith('CONFIG_HZ')}
    check(option_set(cfg)==option_set(gb.CONFIG),'non-timer config drift')
    with tempfile.TemporaryDirectory(dir=g.WORK,prefix='timer-') as tmp:
        mounted=[]
        try:
            for n,_,txt in overlays:
                f=Path(tmp)/n;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(txt.encode('latin1'))
                sp.run(['mount','--bind',f,g.SRC/n],check=True);mounted.append(g.SRC/n)
            invoke(['-j8','zImage'],'build.log')
        finally:
            for path in reversed(mounted):sp.run(['umount',path],check=True)
    gb.check_guest();gb.verify_config();check(option_set(cfg)==option_set(gb.CONFIG),'build config drift')
    mp=(BUILD/'System.map').read_text();check(all(re.search(' '+n+'$',mp,re.M) for n in ['binder_ioctl','sys_getrandom','brd_init','v2m_read_counter','register_current_timer_delay']),'missing symbols')
    check(not re.search(r' (mmc_rescan|mmc_start_host|mmc_blk_probe|msmsdcc_probe|sdhci_msm_probe|liquid_trial_layout)$',mp,re.M),'unexpected storage')
    mod=sp.run(['scripts/mod/modpost','-E','-o','/dev/null','vmlinux.o'],cwd=BUILD,capture_output=True,timeout=60);check(not mod.returncode and not re.search(rb'section mismatch|^ERROR:',mod.stderr+mod.stdout,re.M|re.I),'modpost')
    z=REPORT/'vexpress-only.zImage';shutil.copyfile(BUILD/'arch/arm/boot/zImage',z);shutil.copyfile(cfg,REPORT/'guest.config')
    record=dict(kernel=g.sha(z),config=g.sha(cfg),ramdisk=g.sha(g.RD),modpost=0,script=g.sha(Path(__file__)),platform='VExpress only',physical_operations=False,driver_and_random_unchanged=True)
    (REPORT/'build.json').write_text(json.dumps(record,indent=2)+'\n');print(record,flush=True)


def run(label):
    gb.check_guest();gb.verify_config()
    control=gb.REPORT,gb.BUILD,gb.CONFIG,gb.Z
    try:
        gb.REPORT,gb.BUILD,gb.CONFIG,gb.Z=REPORT,BUILD,BUILD/'.config',REPORT/'vexpress-only.zImage'
        return gb.run_guest(label,cpus=4)
    finally:gb.REPORT,gb.BUILD,gb.CONFIG,gb.Z=control


if __name__=='__main__':
    build();check(run('first'),'see guest-only result')
