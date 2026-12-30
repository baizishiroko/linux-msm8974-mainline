"""Pack A12 sh/Toybox into the previously tested no-MMC RAM boot envelope."""
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import re
import secrets
import subprocess as sp
import struct
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tools'))
from pack_boot import parse_image,pack_image

MAINLINE_CMDLINE=('console=lqram0 '
                  'maxcpus=1 cpuidle.off=1 clk_ignore_unused regulator_ignore_unused '
                  'reboot=w panic=5 NODLOAD=1')

def sha(data): return hashlib.sha256(data).hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def command(*args,**kw): return sp.check_output(list(map(str,args)),timeout=40,**kw)

def main(mainline=False):
    tag=secrets.token_hex(3).upper()
    out=ROOT/('out/ram62-proof' if mainline else 'out/ram12-proof')/tag
    out.mkdir(parents=True,exist_ok=False)
    work=Path('/root/a12/ram-tests')/tag
    work.mkdir(parents=True,exist_ok=False)
    kernel_dir=ROOT/('out/upgrade-612-physical-01' if mainline else 'out/ram11-proof')
    cfg=(kernel_dir/'kernel.config').read_bytes()
    require(not re.search(rb'^CONFIG_(MMC|MMC_.+|USB_STORAGE|MSM_DLOAD_MODE)=[ym]',cfg,re.M),'storage enabled')
    required=(('WATCHDOG','QCOM_WDT','SYSCON_REBOOT_MODE','PSTORE_RAM') if mainline else
              ('MSM_WATCHDOG_V2','ANDROID_RAM_CONSOLE'))+('ANDROID_BINDER_IPC','RD_GZIP')
    require(all(('CONFIG_'+key+'=y\n').encode() in cfg for key in required),
            'missing diagnostic or return configuration')
    envelope=ROOT/'out/ram11-proof/probe-491873.img'
    proof=json.loads(envelope.with_suffix('.json').read_text())
    require(sha(envelope.read_bytes())==proof['boot'],'old envelope drift')
    h,(kernel,_,second,dt,_)=parse_image(envelope)
    require(h['id_matches_payload'] and not second and sha(kernel)==proof['kernel'] and
            sha(dt)==proof['dt'] and
            sha((ROOT/'out/ram11-proof/kernel.config').read_bytes())==proof['config'],
            'no-MMC envelope mismatch')
    baseline=ROOT/'out/boot-hh11edp-jb43-edp.img'
    require(sha(baseline.read_bytes())==proof['baseline'],'fallback drift')
    if mainline:
        meta=json.loads((kernel_dir/'manifest.json').read_text())
        for name,digest in meta['files'].items():
            require(sha((kernel_dir/name).read_bytes())==digest,'mainline artifact changed')
        kernel=(kernel_dir/'zImage').read_bytes()
        board=(kernel_dir/'liquid-ramtest.dtb').read_bytes()
        record=struct.unpack_from('<6I',dt,12)
        require(dt[:4]==b'QCDT' and record[:4]==(126,9,0,0x20000),'board envelope mismatch')
        table=dt[:12]+struct.pack('<6I',*record[:4],4096,len(board))
        dt=table.ljust(4096,b'\0')+board
        dt=dt.ljust((len(dt)+4095)//4096*4096,b'\0')
        h['cmdline']=MAINLINE_CMDLINE
        symbols=(kernel_dir/'System.map').read_text()
        end=re.search(r'^([0-9a-fA-F]+) [A-Za-z] _end$',symbols,re.M)
        require(end is not None and b'CONFIG_PAGE_OFFSET=0xC0000000' in cfg and
                int(end[1],16)-0xC0000000<h['ramdisk_addr'],
                'decompressed kernel overlaps ramdisk address')
    image=Path('/root/a12/liquid-a12-02/candidate.img')
    inventory=json.loads((ROOT/'audit/liquid-a12/system-02/files.json').read_text())
    runtime='/system/system_ext/apex/com.android.runtime'
    payload=work/'payload'; payload.mkdir()
    files={}
    pending=[('/system/bin/sh','/system/bin/sh'),('/system/bin/toybox','/system/bin/toybox'),
             (runtime+'/bin/linker','/system/bin/linker')]
    while pending:
        source,target=pending.pop(0)
        if target in files: continue
        meta=inventory[source.lstrip('/')]
        require(meta['sha256'] and meta['target'] is None,'not a regular binary')
        data=sp.run(['debugfs','-R','cat '+source,str(image)],capture_output=True,
                    check=True,timeout=40).stdout
        require(sha(data)==meta['sha256'] and data[:6]==bytes([127,69,76,70,1,1]) and
                data[18:20]==bytes([40,0]),'ELF hash or architecture mismatch')
        dest=payload/target.lstrip('/'); dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data); dest.chmod(0o755)
        files[target]={'source':source,'sha256':sha(data)}
        dyn=command('readelf','-d',dest,text=True)
        for line in dyn.splitlines():
            if '(NEEDED)' not in line: continue
            lib=line.split('[',1)[1].split(']',1)[0]
            require(re.fullmatch(r'[A-Za-z0-9_.+-]+[.]so',lib) is not None,'dependency name')
            original='/system/lib/'+lib
            ref=inventory.get(original.lstrip('/'))
            require(ref is not None,'missing system dependency')
            if ref['target']:
                require(ref['target']=='/apex/com.android.runtime/lib/bionic/'+lib,'unexpected library alias')
                original=runtime+'/lib/bionic/'+lib
            pending.append((original,'/system/lib/'+lib))
    loader_config=('dir.system = /system/bin\n[system]\n'
                   'namespace.default.isolated = false\n'
                   'namespace.default.search.paths = /system/lib\n')
    extra_files={'/linkerconfig/ld.config.txt':loader_config.encode()}
    for target,data in extra_files.items():
        dest=payload/target.lstrip('/')
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
    compilers=list(Path('/usr/bin').glob('arm-linux-*-gcc'))
    require(len(compilers)==1,'select exactly one ARM cross compiler')
    cc=compilers[0]
    command(cc,'-static','-Os','-s','-Wall','-Wextra','-Werror',
            *(['-DEXPECTED_KERNEL="6.12.0"'] if mainline else []),
            '-DRUN_TAG="'+tag+'"',ROOT/'tools/a12/ram_init.c','-o',work/'init')
    require('INTERP' not in command('readelf','-l',work/'init',text=True),'PID1 is not static')
    for program,args,want in [('sh',['-c','echo LQ$((6*5))'],b'LQ30\n'),
                              ('toybox',['id','-u'],b'0\n')]:
        proc=sp.run(['unshare','--pid','--fork','--mount-proc','qemu-arm','-L',str(payload),
                     '-E','LD_LIBRARY_PATH='+str(payload/'system/lib'),
                     str(payload/'system/bin'/program),*args],capture_output=True,timeout=15)
        require(proc.returncode==0 and proc.stdout==want and not proc.stderr,
                'ARM binary self-test failed or emitted diagnostics: '+program)
    entries=[]
    dirs={'/dev','/proc','/sys','/data','/system','/system/bin','/system/lib','/linkerconfig'}
    entries.extend('dir '+p+' 0755 0 0' for p in sorted(dirs))
    entries.append('file /init '+str(work/'init')+' 0755 0 0')
    for target in sorted(files): entries.append('file '+target+' '+str(payload/target.lstrip('/'))+' 0555 0 0')
    for target in extra_files:
        entries.append('file '+target+' '+str(payload/target.lstrip('/'))+' 0444 0 0')
    for name,major,minor,mode in [('console',5,1,'0600'),('null',1,3,'0666'),('zero',1,5,'0666'),
                                  ('random',1,8,'0666'),('urandom',1,9,'0666'),('kmsg',1,11,'0600')]:
        entries.append('nod /dev/'+name+' '+mode+' 0 0 c '+str(major)+' '+str(minor))
    archive=command('/root/liquid-mainline/build-liquid/usr/gen_init_cpio','-t','0','-',
                    input=(chr(10).join(entries)+chr(10)).encode())
    listing=command('cpio','-it','--quiet',input=archive,text=False).decode().splitlines()
    require(set(listing)=={p.lstrip('/') for p in dirs}|{'init'}|
            {p.lstrip('/') for p in files}|{p.lstrip('/') for p in extra_files}|
            {'dev/'+name for name in ('console','null','zero','random','urandom','kmsg')},
            'unexpected initramfs entry')
    (work/'ramdisk.gz').write_bytes(gzip.compress(archive,mtime=0))
    (work/'zImage').write_bytes(kernel); (work/'dt.img').write_bytes(dt)
    boot=out/'boot.img'
    pack_image(kernel_path=work/'zImage',ramdisk_path=work/'ramdisk.gz',dt_path=work/'dt.img',
               output_path=boot,cmdline=h['cmdline'],kernel_addr=h['kernel_addr'],
               ramdisk_addr=h['ramdisk_addr'],tags_addr=h['tags_addr'],page_size=h['page_size'])
    verify,parts=parse_image(boot)
    require(verify['id_matches_payload'] and parts[0]==kernel and parts[3]==dt and
            gzip.decompress(parts[1])==archive and boot.stat().st_size<=16777216,'boot roundtrip')
    manifest={'scope':('Physical RAM-only Android 12 binaries on Linux 6.12 no-MMC diagnostic; not full Android'
                       if mainline else 'Physical RAM-only Android 12 binaries on known 3.4.113 no-MMC kernel; not full Android'),
              'tag':tag,'boot_sha256':sha(boot.read_bytes()),'baseline_sha256':proof['baseline'],
              'kernel_sha256':sha(kernel),'config_sha256':sha(cfg),'dt_sha256':sha(dt),
              'files':files,'source_image_expected_sha256':'ac19b92f71e2b15906a960d6f1ac1821bae87b95c81d129be63d1a7c007ff630',
              'generated_files':{p:sha(data) for p,data in extra_files.items()},
              'source_validation':'extracted ELF files checked against system-02 inventory; no bulk image rescan',
              'init_source_sha256':sha((ROOT/'tools/a12/ram_init.c').read_bytes()),
              'packer_sha256':sha(Path(__file__).read_bytes()),'full_android_boot':False,
              'deadline_seconds':75 if mainline else 85,'physical_tested':False,
              'linux_612_candidate':mainline}
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+chr(10))
    print(out,flush=True); print('ARM self-tests and boot roundtrip passed; files',len(files))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mainline',action='store_true')
    main(parser.parse_args().mainline)
