"""Reproduce the physical probe's Linux RAM disks in a storage-free VExpress VM.
No external disks, block passthrough, host network or phone command. Guest only.
WSL: unshare -m --propagation private python3 -B tools/ram11/guest_binder.py
"""
from pathlib import Path
import hashlib, json, os, re, shutil, subprocess as sp, struct, tempfile
import vexpress_guest as g
from test_board import console_markers

REPORT=g.AUDIT/'guest-13'
BUILD=g.WORK/'ram-only-build'
CONFIG=BUILD/'.config'
Z=REPORT/'vexpress-only.zImage'
check=g.check


def check_guest():
    g.verify_inputs()
    check(g.sha(Path(g.__file__))=='4be81a1106bc56eabe5d43bb71c6251ef7117fe982d26cd6a841fde7ea6be4df','guest overlay changed')
    check(g.sha(g.PROBE/'probe-491873.img')=='e7afc98b3b46a5140f869358a58b949bc382a37e40738cb0580eeb374284ca20','probe image')
    raw=(g.PROBE/'probe-491873.img').read_bytes()
    k,_,n,_,_,_,_,page=struct.unpack_from('<8I',raw,8);offset=page+((k+page-1)//page)*page
    check(raw[offset:offset+n]==g.RD.read_bytes(),'guest ramdisk must be byte-identical')
    check(g.sha(g.ROOT/'tools/ram11/test_board.py')=='ed129c618ad5f2a6a6183fc10cf9851cb1461c47820acf675d396e71a56343f6','collector')
    check(g.sha(g.PROBE/'kernel.config')=='1076fde1e166c4067b1b6650d09c8670ebd1a4af58e9bd324f7596450765a533','reference config')
    check(BUILD.resolve()==BUILD and REPORT.resolve()==REPORT,'unsafe work location')


def verify_config():
    cfg=CONFIG.read_text().splitlines();phone=(g.PROBE/'kernel.config').read_text().splitlines()
    expected={x for x in phone if x.startswith('CONFIG_BLK_DEV_RAM')}
    check(expected=={'CONFIG_BLK_DEV_RAM=y','CONFIG_BLK_DEV_RAM_COUNT=16','CONFIG_BLK_DEV_RAM_SIZE=4096'} and expected<=set(cfg),'unexpected memory disk geometry')
    check(not any(re.match(r'^CONFIG_(?:MMC|MMC_.*|ARCH_MSM|MODULES|SCSI|ATA|NETDEVICES|USB_STORAGE|MTD|ANDROID_BINDER_IPC_32BIT|MSM_DLOAD_MODE|IP_PNP|ROOT_NFS)=[ym]$',v) for v in cfg),'unexpected kernel feature')
    check(all('CONFIG_'+n+'=y' in cfg for n in ['DEFAULT_SECURITY_SELINUX','SECURITY_SELINUX','ANDROID_BINDER_IPC','ARCH_VEXPRESS_CA9X4','SERIAL_AMBA_PL011_CONSOLE','BLK_DEV_INITRD','RD_GZIP','NEON','SYSFS','PROC_FS','UNIX']),'guest dependencies')
    check('CONFIG_ANDROID_BINDER_DEVICES="binder,hwbinder,vndbinder"' in cfg and not any('nfsroot=' in l for l in cfg),'guest devices')


def build():
    check_guest();check(os.geteuid()==0 and os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt') and sp.check_output(['findmnt','-no','PROPAGATION','-T','/'],text=True).strip()=='private','private build only')
    check(not os.path.lexists(REPORT) and not os.path.lexists(BUILD) and not (g.SRC/'.config').exists() and not (g.SRC/'include/config').exists(),'existing output or in-tree build')
    REPORT.mkdir();BUILD.mkdir();shutil.copyfile(g.CONFIG,CONFIG)
    sp.run([g.SRC/'scripts/config','--file',CONFIG,'--enable','BLK_DEV_RAM','--set-val','BLK_DEV_RAM_COUNT','16','--set-val','BLK_DEV_RAM_SIZE','4096'],check=True)
    args=['make','-C',str(g.SRC),'O='+str(BUILD),'ARCH=arm','CROSS_COMPILE='+g.CROSS,'CC='+g.CROSS+'gcc','KCFLAGS=-I'+str(g.WORK/'include'),'KAFLAGS=-I'+str(g.WORK/'include'),'CFLAGS_pid.o=-include linux/proc_fs.h','CONFIG_NO_ERROR_ON_MISMATCH=']
    def run(extra,file):
        with (REPORT/file).open('xb') as stream:
            rc=sp.run(args+extra,input=b'\n'*512,stdout=stream,stderr=sp.STDOUT,timeout=600).returncode
        if rc:
            lines=(REPORT/file).read_text(errors='replace').splitlines();print([l[:160] for l in lines if re.search(r'error:|undefined reference|No rule to make|multiple definition',l,re.I)][:12],flush=True)
            raise RuntimeError('build failed: '+file)
    run(['oldconfig'],'config.log');verify_config()
    with tempfile.TemporaryDirectory(dir=g.WORK,prefix='brd-guest-') as temp:
        mounts=[]
        try:
            for name,_,data in g.overlays():
                p=Path(temp)/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data.encode('latin1'))
                sp.run(['mount','--bind',p,g.SRC/name],check=True);mounts.append(g.SRC/name)
            run(['-j8','zImage'],'build.log')
        finally:
            for path in reversed(mounts):sp.run(['umount',path],check=True)
    check_guest();verify_config();mp=(BUILD/'System.map').read_text()
    check(all(re.search(r' '+n+'$',mp,re.M) for n in ['binder_ioctl','sys_getrandom','brd_init','sched_clock_register']),'missing guest symbols')
    check(not re.search(r' (mmc_rescan|mmc_start_host|mmc_blk_probe|msmsdcc_probe|sdhci_msm_probe|liquid_trial_layout)$',mp,re.M),'storage driver present')
    mod=sp.run(['scripts/mod/modpost','-E','-o','/dev/null','vmlinux.o'],cwd=BUILD,capture_output=True,timeout=60);check(mod.returncode==0 and not re.search(rb'section mismatch|^ERROR:',mod.stdout+mod.stderr,re.M|re.I),'modpost')
    shutil.copyfile(BUILD/'arch/arm/boot/zImage',Z);shutil.copyfile(CONFIG,REPORT/'guest.config')
    manifest={'platform':'VExpress guest only; no device boot image','kernel':g.sha(Z),'config':g.sha(CONFIG),'ramdisk':g.sha(g.RD),'overlay_source':g.sha(Path(g.__file__)),'modpost':mod.returncode,'source_hashes':g.PIN,'physical_operations':False}
    with (REPORT/'build.json').open('x') as file:json.dump(manifest,file,indent=2)
    print('Guest-only build OK',manifest['kernel'],flush=True)


def run_guest(label, cpus=2):
    check_guest();verify_config();meta=json.loads((REPORT/'build.json').read_text());check(meta['ramdisk']==g.sha(g.RD) and meta['config']==g.sha(CONFIG) and meta['kernel']==g.sha(Z) and meta['modpost']==0,'input drift')
    check(cpus in (1,2,4) and re.fullmatch('[a-z0-9-]+',label),'invalid run');result=REPORT/(label+'.json');check(not result.exists(),'existing test')
    cmd=['qemu-system-arm','-machine','vexpress-a9','-cpu','cortex-a9','-m','512M','-smp',str(cpus),'-accel','tcg','-nic','none','-audio','none','-display','none','-serial','stdio','-monitor','none','-no-reboot','-kernel',str(Z),'-initrd',str(g.RD),'-append','console=ttyAMA0,115200 rdinit=/init loglevel=7 panic=3 enforcing=1']
    try:
        proc=sp.run(cmd,capture_output=True,stdin=sp.DEVNULL,timeout=75);text=proc.stdout;rc=proc.returncode
    except sp.TimeoutExpired as exc:rc=124;text=exc.stdout or b''
    text=text.decode('utf-8','replace').replace('\r','');markers=console_markers(text,'491873');err=any(t in text for t in ['Kernel panic','kernel BUG','Oops:']);success=rc==0 and not err and all(k in markers for k in ('begin','selinuxfs=1','binder=8 hw=8 vnd=8','sh=1 status=0','toybox=1 status=0','enforcing=yes','service=1 status=0','return=bootloader')) and any(re.fullmatch('done=00[37BF]F',s) for s in markers)
    rec={'scope':'VExpress QEMU, kernel enforcing flag only, no Android policy loaded by this minimal probe; no LIQUID boot or rollback proof','cpus':cpus,'guest_kernel':meta['kernel'],'ramdisk':meta['ramdisk'],'guest_exit':rc,'serial_bytes':len(text),'markers':markers,'panic_or_oops':err,'random_ready_message':bool(re.search(r'random: .*pool is initialized',text)),'service_probe_pass':success,'device_operations':False,'deployment_approved':False}
    with result.open('x') as stream:json.dump(rec,stream,indent=2);stream.write('\n')
    print(json.dumps(rec,indent=2),flush=True);return success


if __name__=='__main__':
    build();check(run_guest('first'),'guest run incomplete; see fixed diagnostics')
