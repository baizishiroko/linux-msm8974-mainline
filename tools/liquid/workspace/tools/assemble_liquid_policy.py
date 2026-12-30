"""Build a separate, verified offline API-30 system image. Never deploy or touch a phone.
Run with: unshare -m --propagation private python3 -B tools/assemble_liquid_policy.py
"""
import ctypes as ct
import ctypes.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import sys
import tempfile

import liquid_policy as lp
from repair_liquid_offline import ROOT, SIZE, digest, fsck, metadata, mounted, regular, require

BUNDLE = ROOT / 'audit/liquid-a11-policy-01'
PREV = ROOT / 'audit/liquid-a11-offline-02'
REPORT = ROOT / 'audit/liquid-a11-offline-03'
OUT = ROOT / 'out/liquid-a11-offline-03'
OLD_BIN = '6878cce2954238f31e670c0203caee0b102c055fd87ce4bcd5667bdfc5a870d2'
NEW_BIN = 'a8b3657a3aa8e79de9a74781e3766871b5087abd9e3b0309de8d2f37d08b8b46'
PINNED = {ROOT/'tools/liquid_policy.py':'07fb6560113aa97592f7c692d4d9c0ef85d788788b6933c9e04d6340de6aac70',
          ROOT/'tools/repair_liquid_offline.py':'c3a4ac6b1e739a59f0d5470c3cb2edba9a712bd5eb2b984da1c80f74edc2b460',
          ROOT/'audit/inspect_android.py':'0400bacebd7e63a9321e1d562687f2faf492d584c58167de5e57f28d4019b97b',
          BUNDLE/'summary.json':'e620ad1177c9657508d805cea75c3c55bef81d4f7f51c54cf2ea97c924a3e3fb'}


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def parse_db(data):
    require(len(data) > 32 and struct.unpack_from('<II8sI',data)==(0xf97cff8c,8,b'SE Linux',30),'bad policy version')
    lib=ct.CDLL(ctypes.util.find_library('sepol'))
    ptr=ct.c_void_p
    lib.sepol_policydb_create.argtypes=[ct.POINTER(ptr)]
    lib.sepol_policydb_free.argtypes=[ptr]
    lib.sepol_policydb_free.restype=None
    lib.sepol_policydb_from_image.argtypes=[ptr,ptr,ct.c_size_t,ptr]
    lib.sepol_policydb_mls_enabled.argtypes=[ptr]
    db=ptr()
    require(lib.sepol_policydb_create(ct.byref(db))==0, 'policy reader')
    try:
        buf=ct.create_string_buffer(data)
        require(lib.sepol_policydb_from_image(None,buf,len(data),db)==0 and
                lib.sepol_policydb_mls_enabled(db)==1,'libsepol read or MLS validation')
    finally:
        lib.sepol_policydb_free(db)


def strict(work, inputs, expected):
    run=lp.compile_policy(work,inputs)
    require(run.returncode==0 and not run.stderr.strip(), 'strict CIL compilation: '+run.stderr[:160])
    require((work/'policy.bin').read_bytes()==expected, 'binary not derived from these exact CIL files')


def verify_bundle(work):
    require(all(p.resolve()==p and digest(p)==v for p,v in PINNED.items()),'input identity changed')
    record=load(BUNDLE/'summary.json'); prior=load(PREV/'repair.json')
    require(prior['candidate_sha256']==record['candidate_source']==lp.IMAGE_SHA and prior['fsck_and_readonly_readback'] and not prior['deployment_approved'],'source record')
    require(record['input_sha256']==lp.INPUTS and record['strict_compile_exit']==0 and record['remaining_diagnostics']==0 and not record['deployment_approved'],'strict policy record')
    original=lp.load_inputs(); restricted,counts,changes=lp.tighten(original)
    require(counts==record['edits'] and changes==load(BUNDLE/'grant-delta.json'),'reduction proof')
    checks=('(neverallow ', '(neverallowx ', '(mlsconstrain ', '(constrain ', '(allowx ', '(typetransition ')
    for key in lp.INPUTS:
        data=lp.encode(restricted[key])
        require((BUNDLE/key).resolve()==BUNDLE/key and (BUNDLE/key).read_bytes()==data and lp.hash_bytes(data)==record['revised_sha256'][key],'policy file '+key)
        require([x for x in original[key] if x.startswith(checks)]==[x for x in restricted[key] if x.startswith(checks)],'protected statements changed')
        require(not any(x.startswith('(typepermissive ') for x in restricted[key]),'permissive domain')
    binary=(BUNDLE/'policy.bin').read_bytes()
    require(lp.hash_bytes(binary)==record['binary_sha256']==NEW_BIN,'binary hash')
    parse_db(binary)
    strict(work/'independent',restricted,binary)
    # Confirm the compiler still rejects the original unrestricted Bluetooth ioctl grant.
    bad={k:v.copy() for k,v in restricted.items()}; plat=next(iter(original))
    grant,=[x for x in original[plat] if x.startswith('(allow bluetoothdomain bluetooth (unix_stream_socket ') and 'ioctl' in x]
    bad[plat].append(grant); negative=lp.compile_policy(work/'negative',bad)
    require(negative.returncode!=0 and 'neverallowx check failed' in negative.stderr,'negative control failed')
    return original,restricted,binary


def pairs(cil):
    keys=list(lp.INPUTS)
    return {k:(lp.hash_bytes(lp.encode(cil[keys[i]])+lp.encode(cil[keys[i+1]]))+'\n').encode('ascii')
            for k,i in [('plat',0),('system_ext',2)]}


def scoped_files(root, original, restricted, binary):
    # Rebuild policy and derived metadata as a unit. Do not relabel an older binary.
    for name,expected in lp.INPUTS.items():
        require(digest(regular(root,name))==expected,'image CIL mismatch')
    require(digest(regular(root,lp.BINARY))==OLD_BIN,'previous binary mismatch')
    require(regular(root,'vendor/etc/selinux/plat_sepolicy_vers.txt').read_bytes().strip()==b'30.0','vendor version')
    for name in ['system/etc/selinux/mapping/30.0.compat.cil','system/product/etc/selinux/product_sepolicy.cil',
                 'system/product/etc/selinux/mapping/30.0.cil','vendor/etc/selinux/nonplat_sepolicy.cil']:
        require(not os.path.lexists(root/name),'unreviewed policy input: '+name)
    updates={name:lp.encode(restricted[name]) for name in lp.INPUTS if original[name]!=restricted[name]}
    require(len(updates)==4,'unexpected CIL set');updates[lp.BINARY]=binary
    for group,directory in [('plat','system'),('system_ext','system/system_ext'),('product','system/product')]:
        suffix=group+'_sepolicy_and_mapping.sha256'; system=directory+'/etc/selinux/'+suffix; vendor=lp.BINARY+'.'+suffix
        old=regular(root,system).read_bytes();peer=regular(root,vendor).read_bytes()
        if group=='product':
            require(old==peer==(lp.hash_bytes(b'')+'\n').encode(),'product mapping mismatch');continue
        require(old==pairs(original)[group] and peer!=old,'unexpected source fingerprints')
        updates[system]=updates[vendor]=pairs(restricted)[group]
    return updates


def build():
    require(os.geteuid()==0 and len(sys.argv)==1 and not sys.flags.optimize,'requires WSL root, no arguments')
    require(os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt') and sp.check_output(['findmnt','-n','-o','PROPAGATION','-T','/'],text=True).strip()=='private','private namespace required')
    for p in (REPORT,OUT):require(not os.path.lexists(p) and p.resolve()==p,'output exists or redirected')
    require(min(shutil.disk_usage(OUT.parent).free,shutil.disk_usage('/root').free)>SIZE+512*1024**2,'storage capacity')
    with tempfile.TemporaryDirectory(prefix='liquid_checks_',dir='/root') as tmp:
        work=Path(tmp);mnt=work/'mnt';mnt.mkdir();image=work/'candidate.img'
        original,restricted,binary=verify_bundle(work)
        print('Pinned CIL and libsepol version-30 readback passed. Strict build matches; negative control rejected.',flush=True)
        source=lp.SOURCE;stamp=source.stat();require(source.resolve()==source and source.is_file() and stamp.st_size==SIZE,'input type')
        with source.open('rb') as inp,image.open('xb') as out:shutil.copyfileobj(inp,out,8*1024*1024)
        require(digest(image)==lp.IMAGE_SHA,'independent copy hash');fsck(image)
        with mounted(image,mnt,False):
            updates=scoped_files(mnt,original,restricted,binary)
            attrs={name:metadata(regular(mnt,name)) for name in updates}
            require(all('security.selinux' in v[-1] for v in attrs.values()),'missing security label')
            manifest={name:{'before':digest(mnt/name),'after':lp.hash_bytes(data)} for name,data in updates.items()}
            for name,data in updates.items():
                p=regular(mnt,name)
                with p.open('r+b') as stream:stream.write(data);stream.truncate();stream.flush();os.fsync(stream.fileno())
                require(metadata(p)==attrs[name], 'mode, identity or labels changed')
        fsck(image)
        with mounted(image,mnt,True):
            for name,data in updates.items():
                p=regular(mnt,name);require(metadata(p)==attrs[name] and p.read_bytes()==data,'policy readback mismatch')
            actual={n:regular(mnt,n).read_text().splitlines() for n in lp.INPUTS}
            require(actual==restricted,'unexpected policy content');db=regular(mnt,lp.BINARY).read_bytes();parse_db(db);strict(work/'recompile',actual,db)
            sp.run([sys.executable,'-B',ROOT/'audit/inspect_android.py',mnt,REPORT],check=True,timeout=480,stdout=sp.DEVNULL)
        audit=load(REPORT/'android.json');base=load(PREV/'android.json');state=audit['selinux']
        require(state['strict_compile_exit']==0 and state['neverallow_diagnostics']==0 and state['precompiled_version']==30 and all(state[g+'_mapping_match'] for g in ('plat','system_ext','product')),'strict mounted audit failed')
        require(not (REPORT/'policy.log').read_bytes().strip(),'new policy diagnostics')
        require({k:v for k,v in audit.items() if k!='selinux'}=={k:v for k,v in base.items() if k!='selinux'},'non-policy inventory drift')
        for name in ('elf.csv','apex.csv','services.csv','symlinks.csv','vintf.csv','review.csv'):
            require((REPORT/name).read_bytes().splitlines()==(PREV/name).read_bytes().splitlines(), 'non-policy inputs changed: '+name)
        require(source.stat().st_mtime_ns==stamp.st_mtime_ns and source.stat().st_ino==stamp.st_ino and source.stat().st_size==SIZE and image.stat().st_size==SIZE,'image changed or resized')
        goal=digest(image);require(goal!=lp.IMAGE_SHA,'unchanged output')
        print('Read-only mounted audit, ext4 and strict recompile passed; publishing offline copy.',flush=True)
        OUT.mkdir();part=OUT/'system.raw.partial';final=OUT/'system.raw.img'
        with image.open('rb') as inp,part.open('xb') as out:shutil.copyfileobj(inp,out,8*1024*1024);out.flush();os.fsync(out.fileno())
        require(digest(part)==goal and not os.path.lexists(final),'published copy verification');part.rename(final)
        result={'scope':'Offline Android 11 image only. Not a deployment or proof of boot, linker namespaces, HAL, policy behavior, or rollback.',
                'deployment_approved':False,'device_test':False,'input_sha256':lp.IMAGE_SHA,'candidate_sha256':goal,'bytes':SIZE,
                'builder_sha256':digest(Path(__file__)),'bundle_binary_sha256':NEW_BIN,'edits':manifest,'strict_policy':state,
                'strict_negative_control_rejected':True,'libsepol_readback_mls':True,'unchanged_runtime_inventories':True,
                'fsck_and_readonly_readback':True,'unresolved_name':load(PREV/'repair.json')['unresolved_name']}
        with (REPORT/'repair.json').open('x') as stream:json.dump(result,stream,indent=2);stream.write('\n')
        require(load(REPORT/'repair.json')==result,'report readback')
        print('Verified host-only output',goal, state,flush=True)


if __name__=='__main__':build()
