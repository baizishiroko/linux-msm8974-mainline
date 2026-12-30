#!/usr/bin/env python3
"""Read-only, offline A12 versus repaired A11 vendor checks. Not a deployment gate.

From the repository root: wsl -u root -- unshare -m --propagation private python3 -B tools/a12/audit_vendor.py
Exit 2 denotes a completed audit with blockers. All images are fixed, read-only inputs.
"""
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess as sp
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path('/mnt/g/msm8974')
OUT = ROOT / 'audit/liquid-a12/vendor-compat'
IMAGES = {
    'a12': (Path('/root/a12/system-squeak-arm32_binder64-ab-vndklite-vanilla.img'), 1444950016,
            'c1d18c8aedef7cfb0949ebc376065d618b322c7b5a43f1d429f345a2b5f69889'),
    'repaired': (ROOT / 'out/liquid-a11-offline-03/system.raw.img', 3221225472,
                 '1d5a7f5a849edbb8eb5aa8a66b2c01917852e5d4b560049299b2df8e35f87fd1'),
    'historical': (Path('/root/a11/system-klte-liquid.img'), 3221225472,
                   'a545b4c4f6b7650f4fd6447ee3070073a83a41b2b1e8d5d9775c0f7719359dd6'),
}
SYS = Path('a12/system')
VEN = Path('repaired/vendor')
OLD = Path('repaired/system')
REF = Path('historical/system/vendor')  # Negative control only. Different layout, not the subject.
PARTS = (SYS, SYS/'system_ext', SYS/'product', VEN, VEN/'odm', Path('repaired/odm'))
MOUNT = 'ro,loop,noload,nosuid,nodev,noexec'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT/'tools'))
from repair_liquid_offline import require, digest
from repair_liquid_runtime import parse_dynsyms


def output(*cmd):
    return sp.check_output(cmd, text=True, timeout=1800).strip()


def identify(key):
    path, size, expected = IMAGES[key]
    require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_size == size, str(path))
    # Hash the NTFS input on its native host; streaming this 3 GiB file through DrvFS can fail with ENOMEM.
    if key == 'repaired':
        win = output('/usr/bin/wslpath', '-w', path)
        require(win.lower() == r'g:\msm8974\out\liquid-a11-offline-03\system.raw.img', 'unexpected shared path')
        # Avoid the inherited Windows PowerShell module path and provider state.
        # The native launcher hashes a fixed validated filename, without a shell.
        native = '/mnt/c/Users/Administrator/AppData/Local/Python/pythoncore-3.15-64/python.exe'
        command = ('import hashlib,sys; '
                   'f=open(sys.argv[1], "rb"); '
                   'print(hashlib.file_digest(f, "sha256").hexdigest()); f.close()')
        actual = sp.check_output([native, '-I', '-c', command, win],
                                 text=True, timeout=180).strip().lower()
    else:
        actual = digest(path)
    require(actual == expected, 'image digest mismatch: ' + key)
    return {'path':str(path), 'bytes':size, 'sha256':actual}


@contextmanager
def readonly(key):
    target = Path(key)
    target.mkdir()
    sp.run(['mount', '-t', 'ext4', '-o', MOUNT, IMAGES[key][0], target], check=True)
    try:
        prop, fs, dev, opts = output('findmnt','-n','-o','PROPAGATION,FSTYPE,SOURCE,OPTIONS','-M',target).split()
        flags = set(opts.split(','))
        require(prop == 'private' and fs == 'ext4' and re.fullmatch('/dev/loop[0-9]+',dev), 'mount scope')
        require({'ro','noexec','nodev','nosuid'} <= flags and flags & {'noload','norecovery'}, 'mount flags')
        require(output('blockdev','--getro',dev) == '1', 'loop must be read-only')
        require(output('losetup','-n','-O','BACK-FILE',dev) == str(IMAGES[key][0]), 'loop backing file')
        yield {'propagation':prop, 'options':opts, 'filesystem':fs, 'loop_read_only':True}
    finally:
        sp.run(['umount',target], check=True)


def regular(p):
    require(p.absolute() == p.resolve(strict=True) and p.is_file(), 'not a regular input: ' + str(p))
    return p


def metadata(files):
    return {str(p): {'sha256':digest(regular(p)), 'bytes':p.stat().st_size} for p in files}


def compile_cil(label, files):
    # Keep production MLS/policy version, all neverallow assertions, no source edits.
    cmd = ['/usr/bin/secilc','-m','-M','true','-G','-c','30','-o','/dev/null','-f','/dev/null',*map(str,files)]
    info = metadata(files)
    proc = sp.run(cmd, timeout=600, text=True, capture_output=True, check=False)
    text = proc.stderr + proc.stdout
    log = Path(label + '.log')
    log.write_text(text, encoding='utf-8')
    return {'argv':cmd, 'ordered_input_files':info, 'exit':proc.returncode,
            'clean_compile':proc.returncode == 0 and not text.strip(), 'diagnostics_file':log.name,
            'diagnostics_sha256':digest(log), 'first_lines':text.splitlines()[:6],
            'AST_resolution_failed':'Failed to resolve AST' in text,
            'neverallow_diagnostics':text.count('neverallow check failed'),
            'neverallowx_diagnostics':text.count('neverallowx check failed')}


def platform(system):
    paths = []
    for folder, name in [(system,'plat'),(system/'system_ext','system_ext'),(system/'product','product')]:
        base = folder/'etc/selinux'
        paths += [base/(name+'_sepolicy.cil'), base/'mapping/30.0.cil', base/'mapping/30.0.compat.cil']
    return paths


def policy():
    def vendor(folder):
        se = folder/'etc/selinux'
        require(regular(se/'plat_sepolicy_vers.txt').read_text().strip() == '30.0', 'vendor API mismatch')
        return [se/'plat_pub_versioned.cil',se/'vendor_sepolicy.cil']
    new, old, repaired, ref = platform(SYS), platform(OLD), vendor(VEN), vendor(REF)
    optional = new + [p/'etc/selinux/odm_sepolicy.cil' for p in PARTS[-2:]]
    missing = [str(p) for p in optional if not os.path.lexists(p)]
    require(all(p.exists() for p in new[:4]) and not any(p.exists() for p in optional[9:]), 'review split inputs')
    new = [p for p in new if p.exists()]
    old = [p for p in old if p.exists()]
    joins = {}
    for folder, name in [(SYS,'plat'),(SYS/'system_ext','system_ext'),(SYS/'product','product')]:
        suffix = name+'_sepolicy_and_mapping.sha256'
        p = folder/'etc/selinux'/suffix
        v = VEN/'etc/selinux'/('precompiled_sepolicy.'+suffix)
        a = regular(p).read_text().strip() if p.exists() else None
        b = regular(v).read_text().strip() if v.exists() else None
        joins[name] = {'platform':a, 'vendor':b, 'match':a is not None and a == b}
    combos = {'a12-repaired':new+repaired, 'a12-historical-control':new+ref, 'a11-repaired-control':old+repaired}
    runs = {label:compile_cil(label,files) for label,files in combos.items()}
    source = {p:regular(p).read_text().splitlines() for p in new+old+repaired+ref}
    def declarations(files):
        return {m[1]:f'{p}:{n}' for p in files for n,line in enumerate(source[p],1)
                if (m:=re.fullmatch(r'\((?:type|typeattribute|typealias) ([\w.-]+)\)',line))}
    previous = declarations(old)
    removed = previous.keys() - declarations(new+repaired).keys()
    def hits(files, names):
        records = []
        for p in files:
            for n,line in enumerate(source[p],1):
                found = set(re.findall(r'[\w.-]+',line.split(';',1)[0])) & names
                if found:
                    records.append({'source':f'{p}:{n}', 'generated_cap':line.startswith('(typeattributeset liquid_cap_'),
                                    'symbols':sorted(found), 'statement':line.split(' ',2)[:2]})
        return records
    refs = hits(repaired,removed)
    symbols = {name for row in refs for name in row['symbols']}
    active = new+repaired
    return {'compiler_versions':output('dpkg-query','-W','secilc','libsepol2').splitlines(),
            'compiler_sha256':digest(Path('/usr/bin/secilc')), 'vendor_platform_api':'30.0',
            'missing_split_inputs':missing,'precompiled_fingerprints':joins,
            'old_binary_sha256':digest(regular(VEN/'etc/selinux/precompiled_sepolicy')),
            'strict_runs':runs, 'assertion_count':sum(l.startswith(('(neverallow ','(neverallowx ')) for p in active for l in source[p]),
            'permissive':{f'{p}:{n}':l for p in active for n,l in enumerate(source[p],1) if l.startswith('(typepermissive ')},
            'old_declarations_missing_in_new_input':{s:previous[s] for s in sorted(symbols)},
            'repaired_references':refs, 'historical_references':hits(ref,symbols),
            'interpretation':'Counts are diagnostics, not independent defects. AST failure occurs before assertion verification. The declaration scan covers named simple CIL types/attributes, not all semantics.'}


def arm32(path):
    with path.open('rb') as stream:
        h = stream.read(20)
    return h[:6] == b'\x7fELF\x01\x01' and h[18:20] == b'\x28\x00'


def vndk():
    def package(pb):
        # The pinned manifests begin with protobuf string field 1 and a single-byte length.
        require(pb[0] == 10 and pb[1] < 128, 'unexpected APEX manifest encoding')
        return pb[2:2+pb[1]].decode('ascii')
    archives, flat = {}, {}
    for part in PARTS:
        for p in sorted((part/'apex').glob('com.android.vndk.*')):
            require(not p.is_symlink(), 'unexpected APEX link')
            if p.is_file():
                with zipfile.ZipFile(regular(p)) as z:
                    payload = z.getinfo('apex_payload.img')
                    archives[str(p)] = {'name':package(z.read('apex_manifest.pb')), 'bytes':p.stat().st_size,
                                        'sha256':digest(p),'payload_bytes':payload.file_size,
                                        'zip_payload_stored':payload.compress_type == zipfile.ZIP_STORED,
                                        'zip_crc_ok':z.testzip() is None}
            else:
                manifest = regular(p/'apex_manifest.pb')
                libs = sorted((p/'lib').rglob('*.so'))
                names = {q.name for q in libs}
                lists = {q.name: sorted(set(q.read_text().splitlines()) - names)
                         for q in sorted((p/'etc').glob('vndk*.libraries.*.txt'))}
                flat[str(p)] = {'name':package(manifest.read_bytes()),'manifest_sha256':digest(manifest),
                                'arm32_regular':sum(not q.is_symlink() and arm32(q) for q in libs),
                                'library_entries':len(libs), 'links':sum(q.is_symlink() for q in libs),
                                'list_entries_without_basename':lists}
    now = SYS/'system_ext/apex/com.android.vndk.v30/lib'
    prev = OLD/'system_ext/apex/com.android.vndk.current/lib'
    def hashes(root):
        return {str(p.relative_to(root)):digest(regular(p)) for p in sorted(root.rglob('*.so')) if not p.is_symlink()}
    new, old = hashes(now), hashes(prev)
    write('vndk30-libraries.json',{'a12_v30':new,'a11_v30_reference_only':old})
    layout = {str(p): {str(q.name):os.readlink(q) if q.is_symlink() else 'present' for q in sorted(p.glob('vndk*'))}
              if p.is_dir() else None for x in (SYS,VEN) for p in (x/'lib',x/'lib64')}
    props = {}
    for root in (*PARTS, OLD):
        for name in ('build.prop','default.prop','etc/prop.default','etc/build.prop'):
            path = root/name
            if path.is_file() and not path.is_symlink():
                props[str(path)] = [line for line in regular(path).read_text().splitlines() if re.match(
                    r'ro\.(?:vndk\.|product\.vndk\.|zygote=|treble\.|apex\.|product\.first_api_level=|product\.vendor\.device=|board\.platform=|'
                    r'(?:vendor|system)\.product.cpu.abilist|(?:vendor\.)?build.version.sdk=|actionable_compatible_property=)',line)]
    hooks = {}
    for p in [SYS/'system_ext/etc/init/init.gsi.rc',SYS/'system_ext/etc/init/init.vndk-nodef.rc',SYS/'etc/init/vndk.rc']:
        hooks[str(p)] = {n:l.strip() for n,l in enumerate(regular(p).read_text().splitlines(),1)
                         if re.search(r'ro\.vndk\.version|reboot bootloader|^on (early-init|post-fs)$|persist\.sys\.vndk',l)}
    return {'packaged_apex':archives,'flattened_apex':flat, 'legacy_paths':layout,
            'v30_comparison':{'only_a11':sorted(old.keys()-new.keys()),'only_a12':sorted(new.keys()-old.keys()),
                              'different_hash_same_path':sorted(k for k in old.keys() & new.keys() if old[k]!=new[k]),
                              'identical':sum(old[k] == new[k] for k in old.keys() & new.keys())},
            'static_property_lines':props,'init_lines':hooks,
            'limit':'A11 system properties are baseline only, not part of vendor. A missing early version selects the nodef bootloader reboot branch if imported. Presence and ZIP CRC do not verify APEX activation, provenance or linker access.'}


def vintf():
    files = sorted({p for root in PARTS for p in (root/'etc/vintf').rglob('*.xml')})
    docs = {p:ET.parse(regular(p)).getroot() for p in files}
    manifests, matrices = [], []
    for p,r in docs.items():
        require(r.tag in ('manifest','compatibility-matrix'), 'unexpected VINTF root')
        for hal in r.findall('hal'):
            rec = {'file':str(p), 'side':r.get('type'), 'format':hal.get('format','hidl'),
                   'name':hal.findtext('name'), 'versions':[v.text for v in hal.findall('version')],
                   'interfaces':{i.findtext('name'):[v.text for v in i if v.tag in ('instance','regex-instance')]
                                 for i in hal.findall('interface')}, 'fqnames':[v.text for v in hal.findall('fqname')],
                   'transport':hal.findtext('transport'), 'attributes':hal.attrib}
            if r.tag == 'manifest':
                manifests.append(rec)
            elif hal.get('optional') != 'true':
                matrices.append(rec)
    inv = metadata(files)
    for p,r in docs.items():
        inv[str(p)].update({'root':r.tag,'attributes':r.attrib,'hal_count':len(r.findall('hal')),
                            'kernel_versions':sorted({k.get('version') for k in r.findall('kernel')})})
    device = docs[VEN/'etc/vintf/manifest.xml']
    framework = docs[SYS/'etc/vintf/compatibility_matrix.device.xml']
    mat = {r.get('level'):inv[str(p)]['kernel_versions'] for p,r in docs.items()
           if r.tag == 'compatibility-matrix' and r.get('type') == 'framework' and r.get('level')}
    require(framework.findtext('sepolicy/kernel-sepolicy-version') == '30', 'compiler policy version assumption')
    def exact(req, candidate):
        if any(req[k]!=candidate[k] for k in ('name','format')) or req['side']==candidate['side']:
            return False
        return all((v in candidate['versions'] and i in candidate['interfaces'].get(k,[])) or
                   f'@{v}::{k}/{i}' in candidate['fqnames'] for v in req['versions']
                   for k,instances in req['interfaces'].items() for i in instances)
    needs = [r for r in matrices if r['side']=='device']
    passthrough = [m['name'] for m in manifests if m['side']=='device' and m['transport']=='passthrough']
    write('vintf.json',{'files':inv,'manifest_HALs':manifests,'matrix_required_HALs':matrices})
    return {'xml_files':len(files), 'device_target_level':device.get('target-level'),
            'device_sepolicy':device.findtext('sepolicy/version'), 'kernel_policy_version':framework.findtext('sepolicy/kernel-sepolicy-version'),
            'available_sepolicy':[i.text for i in framework.findall('sepolicy/sepolicy-version')],
            'framework_matrix_kernel_versions':mat,'explicit_target_level_found':device.get('target-level') in mat,
            'device_required_HALs':len(needs),
            'non_exact_matches_for_review':[{'name':r['name'],'requested':r['versions'],
                                             'framework_versions':[v for m in manifests if m['side']=='framework' and m['name']==r['name'] for v in m['versions']],
                                             'note':'A higher HIDL minor version may meet the requirement; this is not a rejection.'}
                                            for r in needs if not any(exact(r,m) for m in manifests)],
            'device_manifest_hal_entries':sum(r['side']=='device' for r in manifests), 'passthrough':sorted(passthrough),
            'host_checkvintf':shutil.which('checkvintf'), 'full_checkvintf_run':False,
            'limit':'Static inventory and exact reverse HIDL references only. No matrix merging, level fallback, version-range analysis, kernel/config, SKU, VTS, interface hashes or HAL registration proof. Legacy is not FCM 5 simply because vendor reports SDK 30.'}


def board():
    hal_files = sorted(p for d in ('lib/hw','bin/hw') for p in (VEN/d).iterdir() if not p.is_symlink() and p.is_file())
    services, references = {}, {}
    for p in sorted((VEN/'etc/init').rglob('*.rc')):
        for n,line in enumerate(regular(p).read_text().splitlines(),1):
            text = line.split('#',1)[0].strip()
            if text.startswith('service '):
                _,name,exe,*_ = text.split()
                services[f'{p}:{n}'] = {'service':name,'binary':exe}
            if re.search(r'/dev/block/|mount_all|/sys/class/|/sys/devices/|/dev/(graphics|kgsl|ion|qseecom)',text):
                references[f'{p}:{n}'] = text.split()[0]+' '+' '.join(a for a in text.split()[1:] if a.startswith('/'))
    fstab = regular(VEN/'etc/fstab.qcom')
    write('board.json',{'hardware_objects':metadata(hal_files), 'declared_services':services, 'path_references':references,
                        'fstab':[l for l in fstab.read_text().splitlines() if l and not l.startswith('#')]})
    return {'hal_files':len(hal_files),'vendor_services':len(services),'hardware_path_references':len(references),
            'board_specific':[p.name for p in hal_files if re.search('samsung|msm8974|lineage',p.name)],
            'limit':'klte (first API 19), not LIQUID. QCOM by-name storage paths require independent isolation proof. Samsung touch/light/sensors, display/graphics, audio, camera, radio, GPS, Wi-Fi, keymaster and other HAL/kernel interfaces need board-specific verification.'}


def elf():
    # Optimistic static union, never load or execute an image binary. Restrict VNDK to v30.
    parsers = {str(p.name):digest(p) for p in (ROOT/'tools/repair_liquid_runtime.py',Path('/usr/bin/readelf'))}
    files = sorted(p for p in VEN.rglob('*') if not p.is_symlink() and p.is_file())
    consumers, foreign = [], []
    for p in files:
        with p.open('rb') as f:
            if f.read(4) == b'\x7fELF':
                (consumers if arm32(p) else foreign).append(p)
    providers = []
    for p in sorted(SYS.rglob('*.so')):
        if p.is_symlink() or not p.is_file() or 'lib' not in p.parts:
            continue
        if any(n.startswith('com.android.vndk.') and n != 'com.android.vndk.v30' for n in p.parts):
            continue
        if arm32(p):
            providers.append(p)
    names, exports, imports, needed = defaultdict(list), {}, {}, {}
    problems = {}
    def read(objects, symbols):
        for start in range(0,len(objects),12):
            chunk = objects[start:start+12]
            cmd = ['/usr/bin/readelf','-W','--dyn-syms' if symbols else '-d', *chunk]
            run = sp.run(cmd,capture_output=True,timeout=120,text=True,errors='replace')
            if run.stderr or run.returncode:
                problems[str(chunk[0])] = {'batch':[str(p) for p in chunk],'exit':run.returncode,'diagnostics':run.stderr}
            if len(chunk) == 1:
                yield chunk[0], run.stdout
            else:
                records = run.stdout.split('File: ')[1:]
                require(len(chunk)==len(records), 'incomplete readelf batch')
                for p,rec in zip(chunk,records):
                    name,_,text = rec.partition('\n')
                    require(name == str(p), 'unexpected readelf order')
                    yield p,text
    for p,text in read(consumers + providers,False):
        needed[p] = re.findall(r'\(NEEDED\).*?\[(.*?)\]',text)
        for name in sorted({p.name,*re.findall(r'\(SONAME\).*?\[(.*?)\]',text)}):
            names[name].append(p)
    required = {n for p in consumers for n in needed[p]}
    selected = set(consumers) | {p for n in required for p in names[n]}
    for p,text in read(sorted(selected),True):
        imports[p], exports[p] = parse_dynsyms(text)
    rows = {}
    missing = defaultdict(list)
    for p in consumers:
        providers_for_p = set(q for n in needed[p] for q in names[n])
        absent = sorted(n for n in needed[p] if not names[n])
        for n in absent:
            missing[n].append(str(p))
        unresolved = imports[p].difference(*(exports[q] for q in providers_for_p))
        rows[str(p)] = {'needed':needed[p], 'missing':absent,'strong_imports':len(imports[p]),
                        'not_in_union_of_direct_exports':sorted(unresolved)}
    write('arm32.json', {'consumer_results':rows,'candidates':{n:list(map(str,names[n])) for n in sorted(required)},
                         'readelf_diagnostics':problems,'excluded_non_arm32_elf':list(map(str,foreign))})
    return {'tools_sha256':parsers, 'vendor_ARM32_elf':len(consumers), 'non_ARM32_elf':len(foreign),
            'provider_pool_A12':len(providers), 'readelf_diagnostic_batches':len(problems),
            'strong_imports':sum(r['strong_imports'] for r in rows.values()),'missing_names':dict(sorted(missing.items())),
            'objects_with_unmatched_imports':sum(bool(r['not_in_union_of_direct_exports']) for r in rows.values()),
            'limit':'Optimistic union of direct providers (filename/SONAME, ARM32 vendor and regular A12 lib/*.so incl. flattened v30, not other VNDK or packed APEX). No namespace/order, symlink alias, transitive, dlopen, service startup or registration proof; misses are for review.'}


def write(name, obj):
    with Path(name).open('x',encoding='utf-8') as out:
        json.dump(obj,out,indent=2,ensure_ascii=False)
        out.write('\n')


def main():
    os.environ['LC_ALL'] = 'C'
    require(os.geteuid()==0 and len(sys.argv)==1, 'WSL root, no arguments')
    require(os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt') and
            output('findmnt','-n','-o','PROPAGATION','-T','/')=='private', 'private namespace required')
    require(OUT.resolve()==OUT and output('findmnt','-n','-o','PROPAGATION','-T',ROOT)=='private', 'output scope')
    OUT.mkdir(parents=True,exist_ok=True)
    require(not any(p.is_file() or p.is_symlink() for p in OUT.iterdir()), 'refuse to overwrite earlier evidence; preserve or move the audit directory before rerun')
    state = {'scope':'Offline A12 original + repaired A11 /vendor; historical /system/vendor is a negative control only.',
             'status':'BLOCKED', 'deployment_approved':False, 'device_test':False,
             'auditor_sha256':digest(Path(__file__)), 'mount_requested':MOUNT,
             'command':'wsl -u root -- unshare -m --propagation private python3 -B tools/a12/audit_vendor.py'}
    before = {key:path.stat() for key,(path,_,_) in IMAGES.items()}
    state['inputs'] = {key:identify(key) for key in IMAGES}
    print('All three exact image digests verified.',flush=True)
    with tempfile.TemporaryDirectory(dir=OUT,prefix='audit-') as run:
        work = Path(run)
        try:
            os.chdir(work)
            with ExitStack() as mounts:
                state['mounts'] = {key:mounts.enter_context(readonly(key)) for key in IMAGES}
                for fn in (policy,vndk,vintf,board,elf):
                    print('Running',fn.__name__,flush=True)
                    state[fn.__name__] = fn()
            for key,(path,_,_) in IMAGES.items():
                prev, now = before[key],path.stat()
                require(all(getattr(prev,k)==getattr(now,k) for k in ('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')), 'input changed: '+key)
            state['all_unmounted_and_input_stat_stable'] = True
            state['not_passed'] = ['A12 and repaired vendor policy compatibility and neverallow verification',
                                   'enforcing-only policy and matching cache fingerprints',
                                   'early VNDK 30 selection and linker namespace resolution',
                                   'checkvintf on final merged partitions with actual kernel/config',
                                   'LIQUID hardware, kernel UAPI, services, storage isolation and rollback']
            state['evidence'] = metadata(sorted(p for p in work.iterdir() if p.is_file()))
            state['evidence'] = {Path(p).name:info for p,info in state['evidence'].items()}
            write('summary.json',state)
            for name in (*state['evidence'],'summary.json'):
                require(not os.path.lexists(OUT/name),'refusing overwrite')
                (work/name).rename(OUT/name)
        finally:
            os.chdir(OUT)
    print('BLOCKED; not deployment evidence:',OUT/'summary.json')
    return 2


if __name__ == '__main__':
    sys.exit(main())
