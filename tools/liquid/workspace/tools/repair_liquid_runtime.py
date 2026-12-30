"""Second LIQUID system candidate, host only. Never stage or boot this output.

Run under WSL: unshare -m --propagation private python3 -B tools/repair_liquid_runtime.py
The first offline candidate and the inventory donor remain unchanged. The exact
consumer/provider pairs, not a same-name file on another ROM, authorize imports.
"""
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile

from repair_liquid_offline import ROOT, SIZE, PROPS, metadata, regular, mounted, fsck, digest, require, active

VERSION = 'liquid-a11-offline-02'
PREV = ROOT/'audit/liquid-a11-offline-01'
SOURCE = ROOT/'out/liquid-a11-offline-01/system.raw.img'
DONOR = ROOT/'out/system-a11-klte.raw.img'
EXPECTED = '397130f1bc2dba1c8be20d307fddcc150ac2874c5ada9e2a3db9b85b015b76e8'
DONOR_ID = '3abb16b9024f0caa04e277c19bc328125e8ff672d7c6e7940eeea1a06a98d31e'
# Consumer SHA-256 -> location of the matching build's library and its SHA-256.
PAIRS = {
 '67d64e78dbd54146176d3c47405776e219166f297d8ac4dd63bf62fd8acbb8c0': ('system/lib', 'f732fd0231dc805dacf6909e5da0177f6d81aa919810ade552e3ed99c6cdbfc5'),
 '37dadaaf1b92713a104ba659eb702302579f8fb4bae7b3b1a677c1720580ca1d': ('system/system_ext/lib', '295991fffc8e576c0049852a09d391495c80d514640efb6a9e930350df11e478'),
 'cba21d6f44d13a5a12aa856045139d1c152e78698b5c81984b446c2964c92bc5': ('system/system_ext/lib', '016eeee9a956427030d2b6afee7acd083df45be4ac0124a03d11035164f1842f'),
 'd2ca289da39354850c6546ce0cf53a434cd9e893764f4231054f20d3d5390070': ('system/system_ext/lib', 'f20b8d3723912be458157e29a1f47601789c7ac66e6a148181f022f1932f7dbd'),
 'd72f6f304294cb2e758eeee6f8931bba18ee94dc1e1f92d33243ca591ddd38ed': ('system/lib', 'de9aa1100234d404e79813ba20a0c7dbe57be1103d3066f5c07395816e789ed6'),
}
LABEL = b'u:object_r:system_lib_file:s0\0'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def rows(p):
    with p.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def file_bytes(img, name):
    require(re.fullmatch(r'(?:system|vendor)/[a-zA-Z0-9@._+/-]+', name) and '..' not in name.split('/'), 'invalid source path')
    return sp.run(['debugfs','-R','cat /'+name,img], capture_output=True, check=True, timeout=40).stdout


def dynamic(data):
    require(data[:6]==b'\x7fELF\x01\x01' and data[18:20]==b'\x28\x00', 'ELF32 ARM required')
    with os.fdopen(os.memfd_create('liquid-readelf',0), 'w+b') as tmp:
        tmp.write(data);tmp.flush()
        report=sp.check_output(['readelf','-W','-d','--dyn-syms','/proc/self/fd/'+str(tmp.fileno())],pass_fds=(tmp.fileno(),),text=True,timeout=30)
    deps=re.findall(r'\(NEEDED\).*?\[(.*?)\]', report)
    sonames=re.findall(r'\(SONAME\).*?\[(.*?)\]', report)
    imports, exports = parse_dynsyms(report)
    return sonames, deps, imports, exports


# GNU readelf on ARM may display IFUNC as the three tokens "<OS specific>: 10".
# Bind, visibility and section, not a fixed column index, delimit the type.
_SYMBOL = re.compile(
    r'^\s*\d+:\s+[0-9a-fA-F]+\s+\S+\s+.+?\s+(GLOBAL|WEAK)\s+'
    r'(DEFAULT|PROTECTED|HIDDEN|INTERNAL)\s+(\S+)\s+(\S+)(?:\s+\(\d+\))?\s*$')


def parse_dynsyms(report):
    imports, exports = set(), set()
    for line in report.splitlines():
        match = _SYMBOL.fullmatch(line)
        if not match:
            continue
        binding, visibility, section, symbol = match.groups()
        if section == 'UND':
            if binding == 'GLOBAL':
                imports.add(symbol)
        elif visibility in ('DEFAULT', 'PROTECTED'):
            exports.add(symbol.replace('@@', '@'))
            if '@@' in symbol:
                exports.add(symbol.split('@@', 1)[0])
    return imports, exports


def providers():
    entries=rows(PREV/'elf.csv')
    present={name for rec in entries if rec['machine']=='ARM' and rec['class']=='ELF32'
             for name in (rec['soname'],Path(rec['path']).name) if name}
    picked={};used=set()
    for rec in entries:
        if rec['machine']!='ARM' or not rec['unresolved_name']:continue
        caller=rec['path']; lib=rec['unresolved_name']
        if caller=='vendor/lib/libbccQTI.so' and lib=='libLLVM.so':continue
        require(caller.startswith(('vendor/bin/hw/','vendor/lib/hw/')) and re.fullmatch(r'[A-Za-z0-9@._+-]+\.so',lib),'unknown unresolved consumer')
        raw=file_bytes(SOURCE,caller);key=sha(raw)
        require(key in PAIRS and key not in used and raw==file_bytes(DONOR,'system/'+caller),'donor consumer mismatch')
        folder,expected=PAIRS[key]; name=folder+'/'+lib;data=file_bytes(DONOR,name)
        require(sha(data)==expected and name not in picked and lib not in present,'provider provenance or duplicate')
        sons,needs,_,exports=dynamic(data);_,caller_needs,imports,_=dynamic(raw)
        require(sons==[lib] and lib in caller_needs and not set(needs)-present and imports & exports, 'incompatible SONAME, needed library or symbol')
        picked[name]=(data,{'sha256':expected,'consumer':caller,'consumer_sha256':key,'matched_symbol_count':len(imports & exports),'needed':needs})
        used.add(key)
    require(used==set(PAIRS) and len(picked)==5,'incomplete provider set')
    return picked


def restricted_rc(text):
    # The absent klte-only audiod is not Android audioserver.  Omit the vendor
    # storage services on this board until physical modem storage is isolated.
    for name,path in [('audiod','/system/bin/audiod'),('rfs_access','/vendor/bin/rfs_access'),('rmt_storage','/vendor/bin/rmt_storage')]:
        pattern=r'(?m)^service '+name+' '+re.escape(path)+r'[ \t]*\n(?:[ \t]+[^\n]*\n)*'
        text,n=re.subn(pattern,'# LIQUID offline: omitted '+name+'\n',text)
        require(n==1 and not any(re.search(r'\b'+name+r'\b',v) for v in active(text)), 'unexpected RC dependency: '+name)
    require('mount_all /vendor/etc/fstab.qcom' in active(text) and any(x.startswith('service thermal-engine ') for x in active(text)), 'unrelated service removed')
    return text


def edits(mnt):
    qcom='vendor/etc/init/hw/init.qcom.rc'
    require(not os.path.lexists(mnt/'system/bin/audiod'), 'audiod present; review before changing')
    changes={qcom:restricted_rc(regular(mnt,qcom).read_text())}
    for key,marker in [('update_engine.rc','enable update_engine'),('cppreopts.rc','mount_all /system/etc/fstab.postinstall'),('gsid.rc','/system/bin/gsid run-startup-tasks')]:
        path='system/etc/init/'+key
        require(any(marker in s for s in active(regular(mnt,path).read_text())), 'unknown board update hook')
        changes[path]='# No A/B, dynamic-system or postinstall target on LIQUID.\n'
    path='system/etc/init/otapreopt.rc'
    changes[path],n=re.subn(r'(?m)^\s*exec - root -- /system/bin/otapreopt_slot[ \t]*$', '\n    # No inactive slot on LIQUID.', regular(mnt,path).read_text())
    require(n==1 and 'restorecon_recursive' in changes[path], 'unexpected otapreopt')
    for path,old in [('system/etc/prop.default','log'),('system/system_ext/build.prop','disable')]:
        text=regular(mnt,path).read_text()
        changes[path],n=re.subn(r'(?m)^ro\.control_privapp_permissions='+old+'$', 'ro.control_privapp_permissions=enforce',text)
        require(n==1 and 'ro.adb.secure=1' in active(changes[path]), 'unexpected privileged app default')
    return changes


def verify_meta(path):
    s=path.stat()
    require(stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode)==0o644 and not s.st_uid and not s.st_gid and s.st_nlink==1, 'library metadata')
    require(os.getxattr(path,'security.selinux')==LABEL and 'security.capability' not in os.listxattr(path), 'library label or capabilities')


def build():
    require(len(sys.argv)==1 and os.geteuid()==0 and os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt') and sp.check_output(['findmnt','-n','-o','PROPAGATION','-T','/'],text=True).strip()=='private','private mount namespace required')
    dest=ROOT/'out'/VERSION; audit=ROOT/'audit'/VERSION
    for d in (dest,audit):require(d.resolve()==d and not os.path.lexists(d),'refuse overwrite: '+str(d))
    for f in (SOURCE,DONOR):require(f.resolve()==f and f.is_file() and f.stat().st_size==SIZE,'expected local file')
    require(json.loads((PREV/'repair.json').read_text())['output_sha256']==EXPECTED,'first candidate provenance')
    inv=rows(ROOT/'out/liquid-audit-20261228-0042/image-inventory.csv');require([x['sha256'].lower() for x in inv if x['path']=='out/system-a11-klte.raw.img']==[DONOR_ID], 'unrecognized donor reference')
    require(min(shutil.disk_usage('/root').free,shutil.disk_usage(dest.parent).free)>SIZE+256*1024**2,'insufficient space')
    original={p:(p.stat().st_ino,p.stat().st_mtime_ns,p.stat().st_size) for p in (SOURCE,DONOR)}
    libs=providers();print('Matched five pinned donor libraries to identical ARM consumers, SONAMEs and imported symbols.',flush=True)
    with tempfile.TemporaryDirectory(prefix='liquid_a11_rt_',dir='/root') as work:
        work=Path(work);mnt=work/'fs';mnt.mkdir();image=work/'work.img'
        with SOURCE.open('rb') as src,image.open('xb') as dst:shutil.copyfileobj(src,dst,8*1024**2)
        require(digest(image)==EXPECTED, 'first candidate hash');fsck(image)
        with mounted(image,mnt,False):
            changes=edits(mnt); saved={}; records={}
            for name,body in changes.items():
                path=regular(mnt,name);saved[name]=metadata(path);require('security.selinux' in saved[name][-1],'missing label')
                records[name]={'before':digest(path),'after':sha(body.encode())}
            for name,(data,rec) in libs.items():
                path=mnt/name
                require(path.parent.resolve(strict=True)==path.parent and not os.path.lexists(path) and os.getxattr(path.parent,'security.selinux')==LABEL, 'library target')
                require(digest(regular(mnt,rec['consumer']))==rec['consumer_sha256'],'consumer drift')
                with path.open('xb') as stream:stream.write(data)
                path.chmod(0o644);os.setxattr(path,'security.selinux',LABEL);verify_meta(path)
            for name,body in changes.items():
                path=regular(mnt,name)
                with path.open('r+b') as stream:stream.write(body.encode());stream.truncate()
                require(metadata(path)==saved[name], 'modified file metadata')
        fsck(image)
        with mounted(image,mnt,True):
            for name,rec in records.items():
                path=regular(mnt,name);require(metadata(path)==saved[name] and digest(path)==rec['after'], 'config readback')
            for name,(_,rec) in libs.items():
                path=regular(mnt,name);verify_meta(path);require(digest(path)==rec['sha256'], 'library readback')
            sp.run([sys.executable,'-B',ROOT/'audit/inspect_android.py',mnt,audit],check=True,timeout=480)
        a=json.loads((audit/'android.json').read_text());props=a['static_properties']
        require(all(props[k]==v for k,v in {**PROPS,'ro.secure':'1','ro.adb.secure':'1','ro.debuggable':'0'}.items()),'startup property regression')
        missing={x['path']:x['unresolved_name'] for x in rows(audit/'elf.csv') if x['unresolved_name']}
        require(a['elf']['count']==2211 and missing=={'vendor/lib/libbccQTI.so':'libLLVM.so','vendor/lib/rfsa/adsp/libadsp_fd_skel.so':'libc.so|libgcc.so'},'unexpected dependency delta')
        services=rows(audit/'services.csv');require(not any(x['service'] in ('audiod','rmt_storage','rfs_access','update_engine','cppreopts','gsid','sudaemon','vendor_flash_recovery') for x in services),'unexpected service')
        require(all('64' in x['executable'] for x in services if x['found_with_apex']=='False') and a['flattened_apex']==24, 'runtime regression')
        require(all((p.stat().st_ino,p.stat().st_mtime_ns,p.stat().st_size)==s for p,s in original.items()),'input drift')
        goal=digest(image);require(image.stat().st_size==SIZE and goal!=EXPECTED,'output size/hash');dest.mkdir();part=dest/'system.raw.partial';final=dest/'system.raw.img'
        with image.open('rb') as src,part.open('xb') as dst:shutil.copyfileobj(src,dst,8*1024**2);dst.flush();os.fsync(dst.fileno())
        require(digest(part)==goal and not os.path.lexists(final),'output verification');part.rename(final)
        result={'scope':'Static ARM32 provider, init and metadata checks only; not runtime linker or HAL proof','input_sha256':EXPECTED,'candidate_sha256':goal,'bytes':SIZE,'builder_sha256':digest(Path(__file__)),'donor_inventory_sha256':DONOR_ID,'donor_proof':'consumer byte equality and per-library SHA-256, not a new whole-donor hash','added':{n:v[1] for n,v in libs.items()},'edits':records,'unresolved_name':missing,'strict_policy':a['selinux'],'fsck_and_readonly_readback':True,'service_path_absent':a['service_path_absent'],'physical_test':False,'deployment_approved':False}
        with (audit/'repair.json').open('x',encoding='utf8') as stream:json.dump(result,stream,indent=2);stream.write('\n')
        print('Offline only',goal,len(libs),'added;',len(missing),'unresolved. Strict compiler exit',a['selinux']['strict_compile_exit'],flush=True)


if __name__=='__main__':build()
