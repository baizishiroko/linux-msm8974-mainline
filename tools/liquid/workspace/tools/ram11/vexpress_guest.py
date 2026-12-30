"""WSL host-only VExpress validation. No phone tools, images for flashing, disks or networking."""
from pathlib import Path
import difflib, hashlib, json, os, re, shutil, struct, subprocess as sp, sys, tempfile, zlib

ROOT = Path(__file__).resolve().parents[2]
SRC = Path('/root/msm8974-hh11/msm8974/work/kernel-8974')
NAME = 'ram11-qemu-vexpress-01'
BASE = ROOT/'out'/NAME
AUDIT = ROOT/'audit'/NAME
PROBE = ROOT/'out/ram11-proof'
WORK = Path('/root/a11/ram11-guest-01')
BUILD = WORK/'build'
CROSS = '/root/gcc48/bin/arm-eabi-'
KERNEL = BUILD/'arch/arm/boot/zImage'
CONFIG = BUILD/'.config'
RD = BASE/'ramdisk.cpio.gz'
PIN = {
    'arch/arm/mm/init.c':'974996d85c68a40a2418834afc3ae560700ab157fedf8f55a838e22ac1e38d54',
    'arch/arm/kernel/process.c':'42f0eb703edef30eb6e08f5c360acc87966f5342a4eca78aec4c9c5c51cb2667',
    'arch/arm/common/gic.c':'12d8ddbd956c9c5117530a477e5ea14203ec1dd496b03ef8f77bb79b1fca0b7e',
    'arch/arm/common/timer-sp.c':'af4692b117a6ec4ea359ed128594a6ca9d137cf60abfb8262045e04db664a242',
    'arch/arm/plat-versatile/sched-clock.c':'49ec50b9db2e8b3f242a7da46011feb0cce4b470dc19467e6f52e9277bc32065',
    'kernel/sched/core.c':'b1f90d3e5b3926ae4e93c740e7dc4584df73525bf788f1f733a52939baecea1a',
    'drivers/gpu/Makefile':'8199837685fc4fdfe5f5add59d874488e620bd8f1563930478c935d6bfb8eeba',
    'drivers/staging/android/binder.c':'71ee8e14b76039e555dfe170303643f31bc018b5d53c801bf2e5a5efdb666de1',
    'drivers/char/random.c':'be7e653d78a1c56682b03d0285c46ba1752f26fea70b9463e9d7f5fef8f61b00',
}


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def verify_inputs():
    for path in (ROOT, BASE, AUDIT, WORK, BUILD, SRC, WORK/'include/mach'):
        check(path.resolve()==path and path.is_dir(), 'unexpected directory '+str(path))
    for name,want in PIN.items():
        check(sha(SRC/name)==want, 'source drift: '+name)
    for name in ('msm_rtb.h','socinfo.h','sec_debug.h'):
        check(sha(WORK/'include/mach'/name)==sha(SRC/'arch/arm/mach-msm/include/mach'/name),'header drift')
    check(sha(RD)=='5a446116cb3cb4898bac3213401c38e84dcea2bd0b6f662d201602834f095880','wrong guest initrd')
    check(sha(CONFIG)=='284c1763e82313bd38811caefa233d12e4241dafe2b222d778da45ff8bdbc43b','not the audited guest .config')
    cfg=CONFIG.read_text().splitlines()
    for opt in 'ARCH_VEXPRESS ARCH_VEXPRESS_CA9X4 GENERIC_SCHED_CLOCK PROC_FS SYSFS NEON VFP ANDROID_BINDER_IPC SERIAL_AMBA_PL011_CONSOLE BLK_DEV_INITRD RD_GZIP DEFAULT_SECURITY_SELINUX SECURITY_SELINUX PID_NS NET_NS'.split():
        check('CONFIG_'+opt+'=y' in cfg, 'missing '+opt)
    check('CONFIG_ANDROID_BINDER_DEVICES="binder,hwbinder,vndbinder"' in cfg,'binder endpoints')
    check(not any(re.match(r'^CONFIG_(MMC|MMC_.+|MODULES|ARCH_MSM|NETDEVICES|USB_STORAGE|MSM_DLOAD_MODE|MSM_RTB|ANDROID_BINDER_IPC_32BIT|IP_PNP|ROOT_NFS|SCSI|ATA|MTD|CPU_FREQ_STAT)=[ym]$',x) for x in cfg),'wrong board configuration')
    check('CONFIG_CMDLINE="console=ttyAMA0,115200 rdinit=/init panic=3"' in cfg,'unexpected boot arguments')


def overlays():
    # Only private guest build inputs. No stubs for Binder, random, memory or SELinux.
    edits={
        # On VExpress RAM starts at 0x60000000. Never pass a nonexistent
        # page-zero bank to bootmem; keep the reservation if page zero is RAM.
        'arch/arm/mm/init.c':[('memblock_reserve(0x0, PAGE_SIZE);',
            'if (memblock_is_region_memory(0, PAGE_SIZE))\n\t\tmemblock_reserve(0x0, PAGE_SIZE);', 1)],
        'arch/arm/kernel/process.c':[('extern void arch_idle(void);', 'static void arch_idle(void) { cpu_do_idle(); }',1)],
        'arch/arm/common/gic.c':[('extern int msm_show_resume_irq_mask;', 'static const int msm_show_resume_irq_mask = 0; /* no MSM resume IRQ logger */',1)],
        'arch/arm/common/timer-sp.c':[('static u32 sp804_read(void)','static u64 sp804_read(void)',1),('setup_sched_clock(sp804_read, 32, rate);','sched_clock_register(sp804_read, 32, rate);',1)],
        'arch/arm/plat-versatile/sched-clock.c':[('static u32 notrace versatile_read_sched_clock(void)','static u64 notrace versatile_read_sched_clock(void)',1),('setup_sched_clock(versatile_read_sched_clock, 32, rate);','sched_clock_register(versatile_read_sched_clock, 32, rate);',1)],
        'kernel/sched/core.c':[('acct_update_power(p, cputime);','#ifdef CONFIG_CPU_FREQ_STAT\n\tacct_update_power(p, cputime);\n#endif',2)],
        'drivers/gpu/Makefile':[('obj-y += gpu_sysfs/', '# VExpress has no Qualcomm GPU sysfs provider',1)],
    }
    for rel, pairs in edits.items():
        before=(SRC/rel).read_bytes().decode('latin1'); after=before
        for old,new,count in pairs:
            check(after.count(old)==count,'unexpected match in '+rel+' for '+old)
            after=after.replace(old,new)
        yield rel,before,after


def build(report):
    check(os.geteuid()==0 and os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt'),'private guest build required')
    check(sp.check_output(['findmnt','-no','PROPAGATION','-T','/'],text=True).strip()=='private','mount propagation')
    check(not (SRC/'.config').exists() and not (SRC/'include/config').exists(),'unclean source')
    verify_inputs()
    report.mkdir(exist_ok=False)
    copies=list(overlays()); diff=''.join(''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),'a/'+n,'b/'+n)) for n,before,after in copies)
    (report/'guest-only.diff').write_bytes(diff.encode('latin1'))
    with tempfile.TemporaryDirectory(prefix='vexpress.',dir=WORK) as folder:
        mounts=[]
        try:
            for n,_,data in copies:
                p=Path(folder)/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data.encode('latin1'))
                sp.run(['mount','--bind',p,SRC/n],check=True);mounts.append(SRC/n)
            args=['make','-C',str(SRC),'O='+str(BUILD),'ARCH=arm','CROSS_COMPILE='+CROSS,'CC='+CROSS+'gcc','KCFLAGS=-I'+str(WORK/'include'),'KAFLAGS=-I'+str(WORK/'include'),'CFLAGS_pid.o=-include linux/proc_fs.h','CONFIG_NO_ERROR_ON_MISMATCH=','-j8','zImage']
            with (report/'build.txt').open('xb') as f:rc=sp.run(args,stdin=sp.DEVNULL,stdout=f,stderr=sp.STDOUT,timeout=600).returncode
            lines=(report/'build.txt').read_text(errors='replace').splitlines()
            if rc:
                print('\n'.join(l[:240] for l in lines if re.search(r'error:|undefined reference|multiple definition|^ERROR:|No rule to make|cannot find',l,re.I))[:2200]);print('\n'.join(lines[-7:]))
                raise RuntimeError('VExpress build failed')
        finally:
            for p in reversed(mounts):sp.run(['umount',p],check=True)
    verify_inputs()
    symbols=(BUILD/'System.map').read_text()
    check(all(re.search(r' '+n+'$',symbols,re.M) for n in ['binder_ioctl','sys_getrandom','sched_clock_register']), 'missing guest symbols')
    check(not re.search(r' (mmc_blk_probe|msm_sdcc_probe|mmc_rescan|sdhci_msm_probe|liquid_trial_layout)$',symbols,re.M),'unexpected storage symbols')
    mod=sp.run(['scripts/mod/modpost','-E','-o','/dev/null','vmlinux.o'],cwd=BUILD,capture_output=True,timeout=80)
    (report/'modpost.txt').write_bytes(mod.stdout+mod.stderr)
    check(mod.returncode==0 and not re.search(rb'section mismatch|^ERROR:',mod.stdout+mod.stderr,re.I|re.M),'guest modpost')
    check(KERNEL.is_file() and KERNEL.stat().st_size>1024**2,'missing zImage')
    z=report/'vexpress-only.zImage';shutil.copyfile(KERNEL,z);shutil.copyfile(CONFIG,report/'guest.config')
    d={'platform':'QEMU vexpress-a9 only, never a LIQUID kernel','kernel':sha(z),'config':sha(CONFIG),'device_operations':False,'sources':PIN,'overlay':sha(report/'guest-only.diff'),'driver_and_random_unchanged':True,'modpost':mod.returncode,'ramdisk':sha(RD)}
    (report/'build.json').write_text(json.dumps(d,indent=2)+'\n');print('Guest built',d['kernel'],flush=True)


def test(report, label):
    verify_inputs();d=json.loads((report/'build.json').read_text()); z=report/'vexpress-only.zImage'
    check(sha(z)==d['kernel'] and sha(CONFIG)==d['config'] and d['modpost']==0 and sha(RD)==d['ramdisk'],'kernel or ramdisk drift')
    check(re.fullmatch('[a-z0-9-]+',label) and not (report/(label+'.json')).exists(),'test label')
    check(sha(ROOT/'tools/ram11/test_board.py')=='ed129c618ad5f2a6a6183fc10cf9851cb1461c47820acf675d396e71a56343f6','marker reader drift')
    from test_board import console_markers
    argv=['qemu-system-arm','-machine','vexpress-a9','-cpu','cortex-a9','-m','512M','-smp','2','-accel','tcg','-display','none','-monitor','none','-audio','none','-nic','none','-no-reboot','-serial','stdio','-kernel',str(z),'-initrd',str(RD),'-append','console=ttyAMA0,115200 rdinit=/init loglevel=7 panic=3']
    print('Starting isolated ARM guest; no disks, network or pass-through',flush=True)
    try:
        run=sp.run(argv,stdin=sp.DEVNULL,capture_output=True,timeout=70);rc=run.returncode;out=run.stdout;err=run.stderr
    except sp.TimeoutExpired as exc:
        rc=124;out=exc.stdout or b'';err=exc.stderr or b''
    text=out.decode('utf-8','replace').replace('\r','');markers=console_markers(text,'491873'); print('Guest serial bytes',len(out),'stderr',err[:320]);print('Markers',markers)
    print('Guest boot categories:',[s[:148] for s in text.splitlines() if re.search(r'Linux version |panic|unhandled fault|failed to execute|no init found|no working init|[Uu]nknown machine|SELinux:  Initializing|pool is initialized|[Ii]nitramfs|VFS: Cannot|[Uu]npacking|Trying to unpack',s)][:14]); print('serial end categories', [s[:125] for s in text.splitlines()[-4:] if re.match(r'^\[\s*\d+\.\d+\] (?:RAM11-|[Kk]ernel|[Rr]estart|[Vv]fs)',s)])
    ok=rc==0 and 'Kernel panic' not in text and all(m in markers for m in ['begin','binder=8 hw=8 vnd=8','sh=1 status=0','toybox=1 status=0','service=1 status=0','return=bootloader']) and any(re.fullmatch(r'done=00[37BF]F',m) for m in markers)
    rec={'scope':'Isolated VExpress only. Not a device boot, full system or physical recovery check.','kernel':d['kernel'],'ramdisk':d['ramdisk'],'guest_exit':rc,'serial_bytes':len(out),'markers':markers,'kernel_panic':'Kernel panic' in text,'service_probe_pass':ok,'device_operations':False,'deployment_approved':False}
    with (report/(label+'.json')).open('x') as f:json.dump(rec,f,indent=2);f.write('\n')
    check(ok,'guest test incomplete; inspect fixed classifications')


if __name__=='__main__':
    check(len(sys.argv)==3 and re.fullmatch('guest-[0-9]{2}',sys.argv[1]), 'pass a unique guest-NN and build or run label')
    directory=AUDIT/sys.argv[1]
    if sys.argv[2]=='build':build(directory)
    else:test(directory,sys.argv[2])
