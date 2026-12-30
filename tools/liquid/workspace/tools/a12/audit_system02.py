#!/usr/bin/env python3
"""Strict offline pair tests for the exact reduced system, without merging vendor.
Run in WSL: unshare -m --propagation private python3 -B tools/a12/audit_system02.py
Exit 2 = audit completed, deployment blocked. Existing results are never overwritten.
"""
from contextlib import ExitStack, chdir
import argparse
from pathlib import Path
import json
import os
import sys
import tempfile
import audit_vendor as v
from prepare_candidate import isolated, DEST, AUDIT, SIZE, require, digest
from inventory import snapshot

PIN = 'ac19b92f71e2b15906a960d6f1ac1821bae87b95c81d129be63d1a7c007ff630'
OUT = AUDIT / 'vendor-system-02'


def prepare_publication(work, image_names):
    mountpoints = [work/name for name in image_names]
    for mountpoint in mountpoints:
        require(not mountpoint.is_symlink() and mountpoint.is_dir() and
                not any(mountpoint.iterdir()), 'mountpoint not empty after unmount')
    require(all((p in mountpoints) or (p.is_file() and not p.is_symlink())
                for p in work.iterdir()), 'unexpected evidence entry before publication')
    for mountpoint in mountpoints:
        mountpoint.rmdir()


def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report-name', default=OUT.name,
                        help='new directory name below audit/liquid-a12; never overwritten')
    args = parser.parse_args()
    require(args.report_name.startswith('vendor-system-02') and
            all(c.isalnum() or c == '-' for c in args.report_name), 'invalid report name')
    OUT = AUDIT / args.report_name
    isolated()
    os.environ['LC_ALL'] = 'C'
    require(OUT.resolve() == OUT and not os.path.lexists(OUT), 'output already exists or is redirected')
    require(v.output('findmnt', '-n', '-o', 'PROPAGATION', '-T', AUDIT) == 'private', 'report propagation')
    previous = AUDIT/'system-02'
    report = json.loads((previous/'liquid-a12-repair.json').read_text())
    require(report['candidate_sha256'] == PIN and not report['vendor_integrated'], 'candidate record')
    # Retain the audited donor paths, mount protections, checks, logs and input roles.
    v.IMAGES['a12'] = (DEST/'candidate.img', SIZE, PIN)
    before = {k: p.stat() for k, (p, _, _) in v.IMAGES.items()}
    result = {'scope': 'system-02 vs two offline vendor policy sets; ELF/VINTF analysis uses repaired klte vendor only',
              'deployment_approved': False, 'status': 'BLOCKED', 'full_audit_passed': False,
              'command': ['unshare', '-m', '--propagation', 'private', 'python3', '-B',
                          'tools/a12/audit_system02.py', '--report-name', args.report_name],
              'scripts': {p.name: digest(p) for p in (Path(__file__), Path(v.__file__))},
              'inputs': {k: v.identify(k) for k in v.IMAGES}}
    print('Pinned candidate, repaired and historical inputs verified', flush=True)
    with tempfile.TemporaryDirectory(dir=AUDIT, prefix='pair-') as tmp:
        work = Path(tmp)
        with chdir(work), ExitStack() as mounts:
            result['mounts'] = {k: mounts.enter_context(v.readonly(k)) for k in v.IMAGES}
            inventory = json.loads((previous/'files.json').read_text())
            require(snapshot(Path('a12')) == inventory, 'full metadata/content readback mismatch')
            result['snapshot_entries_verified'] = len(inventory)
            for check in (v.policy, v.vndk, v.vintf, v.board, v.elf):
                print(check.__name__, flush=True)
                result[check.__name__] = check()
            runs = result['policy']['strict_runs']
            require(runs['a11-repaired-control']['clean_compile'], 'positive control rejected')
            result['platform_only'] = v.compile_cil('a12-platform-only', [v.SYS/'etc/selinux/plat_sepolicy.cil',
                                                v.SYS/'system_ext/etc/selinux/system_ext_sepolicy.cil'])
            require(result['platform_only']['clean_compile'], 'platform baseline rejected')
        for key, (image, _, _) in v.IMAGES.items():
            st = image.stat()
            require(all(getattr(before[key], n) == getattr(st, n) for n in
                        ('st_dev','st_ino','st_size','st_ctime_ns','st_mtime_ns')), 'changed input: '+key)
        require(digest(DEST/'candidate.img') == PIN, 'candidate changed')
        result['all_unmounted_and_input_stat_stable'] = True
        # readonly() unmounts but intentionally leaves its empty mountpoint.
        # Validate and remove those directories before publishing file evidence.
        prepare_publication(work, v.IMAGES)
        result['evidence'] = {p.name: {'bytes':p.stat().st_size, 'sha256':digest(p)} for p in sorted(work.iterdir()) if p.is_file()}
        (work/'summary.json').write_text(json.dumps(result, indent=2)+'\n')
        OUT.mkdir()
        for entry in work.iterdir():
            require(entry.is_file(), 'unexpected evidence entry')
            entry.rename(OUT/entry.name)
    print('BLOCKED:', {k:r['exit'] for k,r in runs.items()})
    return 2


if __name__ == '__main__':
    sys.exit(main())
