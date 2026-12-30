"""Read-only checks for the specific candidate 03, not an init interpreter.
Run from WSL: python3 -B tools/audit_liquid_branches.py
No device calls, no filesystem mounting, and no mutation of previous audits.
"""
from collections import Counter
from pathlib import Path
import json
import os
import re
import subprocess as sp
import sys

from repair_liquid_offline import ROOT, SIZE, active, digest, require
from repair_liquid_runtime import rows, dynamic, sha

ID = '1d5a7f5a849edbb8eb5aa8a66b2c01917852e5d4b560049299b2df8e35f87fd1'
IMAGE = ROOT/'out/liquid-a11-offline-03/system.raw.img'
AUDIT = ROOT/'audit/liquid-a11-offline-03'
HW = 'system/etc/init/hw/'
MAIN = HW+'init.rc'
VENDOR = 'vendor/etc/init/boringssl_self_test.rc'
APEX = 'system/system_ext/apex/'
CONS = 'com.android.conscrypt'
RUNTIME = APEX+'com.android.runtime/lib/bionic/'
ABI = 'ro.product.cpu.abilist'
ARM = 'armeabi-v7a,armeabi'


def read(name, verb='cat'):
    require(re.fullmatch(r'[a-zA-Z0-9_@./+-]+', name) and '..' not in name and not name.startswith('/'), 'bad path')
    proc = sp.run(['debugfs','-R',verb+' /'+name,IMAGE], check=True, capture_output=True,
                  timeout=35,env={**os.environ,'LC_ALL':'C'})
    require(proc.stdout and all(line.startswith(b'debugfs ') for line in proc.stderr.splitlines()), 'cannot read '+name)
    return proc.stdout


def arm(name):
    data = read(name)
    require(data[:6]==b'\x7fELF\x01\x01' and data[18:20]==b'\x28\x00', name+' is not ARM32')
    require(re.search(rb'Mode:\s+0[0-7]*[1357]',read(name,'stat')), 'not executable: '+name)
    return sha(data)


def classify(props, files, services, link):
    require(props.get('ro.zygote')=='zygote32' and props.get(ABI)==props.get(ABI+'32')==ARM and
            props.get(ABI+'64')=='' and 'ro.boot.init_rc' not in props,'different startup configuration')
    disabled = {HW+'init.'+z+'.rc' for z in ('zygote32_64','zygote64','zygote64_32')}
    chosen = HW+'init.'+props['ro.zygote']+'.rc'
    target = 'import /system/etc/init/hw/init.${ro.zygote}.rc'
    commands = [(n,l) for n,lines in files.items() for l in lines]
    imports = [(n,l) for n,l in commands if l.startswith('import ') and ('zygote' in l or l.rstrip('/').endswith('/etc/init/hw'))]
    require(imports==[(MAIN,target)] and target.split(' /')[1].replace('${ro.zygote}',props['ro.zygote'])==chosen, 'unrecognised template import')
    primary = [l for l in files[chosen] if l.startswith('service ')]
    require(len(primary)==1 and primary[0].startswith('service zygote /system/bin/app_process ') and link=='app_process32','zygote mismatch')
    require(len(services)==117 and all(r['found_with_apex'] in ('True','False') for r in services),'inventory drift')
    for row in services:
        prefix='service '+row['service']+' '+row['executable']
        require(sum(l==prefix or l.startswith(prefix+' ') for l in files[row['file']])==1,'declaration mismatch: '+prefix)
    expected = {(f, 'zygote_secondary' if f.endswith('32_64.rc') else 'zygote','/system/bin/app_process64'):'not_imported'
                for f in disabled}
    checks = []
    for bits in ('32','64'):
        for source,stem,suffix,directory,event in [
            (MAIN,'boringssl_self_test','','/system/bin/','early-init'),
            (MAIN,'boringssl_self_test_apex','','/apex/'+CONS+'/bin/','property:apexd.status=ready'),
            (VENDOR,'boringssl_self_test','_vendor','/vendor/bin/','early-init')]:
            service=stem+bits+suffix
            exe=directory+'boringssl_self_test'+bits
            trigger='on '+event+' && property:'+ABI+bits+'=*'
            lines=files[source]
            start='exec_start '+service
            references=[(f,l) for f,l in commands if service in l.split() and not l.startswith('service ')]
            require(references==[(source,start)] and lines.index(start)>0 and lines[lines.index(start)-1]==trigger,'unexpected trigger for '+service)
            i=lines.index('service '+service+' '+exe)+1
            options=[]
            while i<len(lines) and not lines[i].startswith(('on ','service ','import ')):
                options.append(lines[i]); i+=1
            require('reboot_on_failure reboot,boringssl-self-check-failed' in options and not any(l.startswith('class ') for l in options), 'self-test options changed')
            if props[ABI+bits]:
                checks.append(exe)
            else:
                expected[(source,service,exe)]='empty_abilist64_at_normal_trigger'
    require(not any('class_start default' in l for _,l in commands),'default class trigger')
    missing=[(r['file'],r['service'],r['executable']) for r in services if r['found_with_apex']=='False']
    require(Counter(missing)==Counter(expected.keys()),'unexpected missing path')
    secondary = Counter((n,l) for n,l in commands if n not in disabled and 'zygote_secondary' in l.split())
    require(secondary==Counter({(MAIN,'start zygote_secondary'):3, ('system/etc/init/netd.rc','onrestart restart zygote_secondary'):1}), 'secondary request drift')
    classified=[dict(file=f,service=s,executable=e,reason=expected[f,s,e]) for f,s,e in missing]
    return dict(zygote=chosen,app_process_target=link,tests=checks,raw_missing=classified,
                selected_missing=[r for r in classified if r['file'] not in disabled and r['executable'] in checks],
                undefined_secondary_requests=[dict(file=f,command=l,count=v) for (f,l),v in secondary.items()])


def dependencies():
    library='vendor/lib/libbccQTI.so'
    dsp='vendor/lib/rfsa/adsp/libadsp_fd_skel.so'
    table=rows(AUDIT/'elf.csv')
    require(len(table)==2211 and {r['path']:r['unresolved_name'] for r in table if r['unresolved_name']}=={library:'libLLVM.so',dsp:'libc.so|libgcc.so'},'ELF inventory drift')
    obj=read(library); stub=read(dsp)
    require(sha(obj)=='b1f66e0da395f850e96305c7172775ad2d2700c4a97befbe95745b5de4b8bd8e' and
            sha(stub)=='4f4a1bb83b84900e7a0ffbc5d2fca577cf519c323ff7e78217acc9a33aec25fe' and int.from_bytes(stub[18:20],'little')==164,'blob identity')
    soname,needed,imports,_=dynamic(obj)
    require(soname==['libbccQTI.so'] and 'libLLVM.so' in needed and len(imports)==11,'unexpected ARM dependencies')
    matches={}
    for lib in ('libdl.so','libc.so'):
        name,_,_,exports=dynamic(read(RUNTIME+lib))
        require(name==[lib],'provider mismatch')
        matches[lib]=sorted(imports & exports)
    unresolved=sorted(imports-set().union(*matches.values()))
    require(not unresolved,'new symbol deficit')
    return dict(arm=dict(path=library,sha256=sha(obj),needed=needed,matched=matches,unresolved_symbols=unresolved,
                         remaining_loader_dependency='libLLVM.so'),
                dsp=dict(path=dsp,sha256=sha(stub),machine=164,needs_dsp_runtime=['libc.so','libgcc.so']),
                direct_consumers={p:[r['path'] for r in table if Path(p).name in r['needed'].split('|')] for p in [library,dsp]},
                note='DT_NEEDED still matters. dlopen, namespaces, DSP providers and runtime reachability are unverified.')


def main():
    require(IMAGE.resolve()==IMAGE and IMAGE.stat().st_size==SIZE,'input')
    src=IMAGE.stat()
    for file,want in [('services.csv','cd87e840ffb67833bfb5b23fc307955f6ded9cb65c2121f6a8b64a27635809a2'),('elf.csv','057fc7ebc230af72d0d5fb86d9d38236daf080f486e162121b2b100481e51e81')]:
        require(digest(AUDIT/file)==want,file)
    services=rows(AUDIT/'services.csv')
    files={n:active(read(n).decode()) for n in sorted({row['file'] for row in services})}
    props={}
    for n in ['system/etc/prop.default','system/build.prop','system/system_ext/build.prop','vendor/build.prop','system/product/build.prop']:
        for line in active(read(n).decode()):
            key,sep,val=line.partition('=')
            if key in ('ro.zygote','ro.boot.init_rc',ABI,ABI+'32',ABI+'64'):
                require(sep and key not in props,'property override');props[key]=val
    link,=re.findall(r'Fast link dest: "([^"]+)"',read('system/bin/app_process','stat').decode())
    info=classify(props,files,services,link)
    info['executables']={n:arm(n) for n in ['system/bin/'+link]+[p[1:].replace('apex/',APEX,1) for p in info['tests']]}
    info['dependencies']=dependencies()
    rejected=[]
    for name,args in [('nonempty_64',({**props,ABI+'64':'arm64-v8a'},files,services,link)),
                      ('dual_zygote',({**props,'ro.zygote':'zygote32_64'},files,services,link)),
                      ('extra_start',(props,{**files,MAIN:files[MAIN]+['start boringssl_self_test64']},services,link)),
                      ('wrong_link',(props,files,services,'app_process64'))]:
        try: classify(*args)
        except ValueError: rejected.append(name)
        else: raise RuntimeError('negative control accepted: '+name)
    require(digest(IMAGE)==ID and (IMAGE.stat().st_ino,IMAGE.stat().st_size,IMAGE.stat().st_mtime_ns)==(src.st_ino,src.st_size,src.st_mtime_ns),'image drift')
    info.update(scope='Static: default init, standard nonrecursive import, unchanged boot properties, normal property evaluation; service-bearing rc files only. Extra triggers, overrides and live activation not tested.',image_sha256=ID,tool_sha256=digest(Path(__file__)),negative_controls_rejected=rejected,properties=props,device_test=False,deployment_approved=False)
    out=ROOT/'audit/liquid-a11-branches-01'
    require(out.resolve()==out,'output location');out.mkdir()
    with (out/'verified.json').open('x') as f:json.dump(info,f,indent=2);f.write('\n')
    print('Static only:',Counter(x['reason'] for x in info['raw_missing']),len(rejected),'negative tests rejected')


if __name__=='__main__':
    main()
