"""Reduce exceptional GSI grants without relaxing any Android platform constraint."""
from pathlib import Path
import hashlib
import re
import subprocess as sp

from prepare_candidate import require
from liquid_policy import Members, parse_rule

PLAT = 'system/etc/selinux/plat_sepolicy.cil'
EXT = 'system/system_ext/etc/selinux/system_ext_sepolicy.cil'
PINS = {PLAT: '64b07a8c88015abe44c841b7bb48d3bc2bd183885ff490c7ed2527430ac29277',
        EXT: 'd61d07400d67d9fadc49b4242b878ddcea1caa04085d878b345536700647bfeb'}
# Explicitly reviewed PHH system_ext exceptions, keyed to the pinned input only.
# Includes non-LIQUID device controls, root shell writes and vendor property overrides.
RETIRE = {114, 119, 120, 121, 123, 125, 127, 128, 129, 130, 131, 137, 138, 139, 140,
          142, 143, 144, 148, 149, 152, 153, 161, 162, 163, 164, 174, 176, 177,
          178, 216, 229, 252, 254, 256, 258, 260, 409}
# New sets are intersections with the original grant, never substitutes for a
# neverallow. Keep even the overlapping types' non-conflicting permissions.
CUTS = {('domain', 'self', 'process'): ('base_typeattr_27', {'fork'}),
        ('dumpstate', 'property_type', 'file'): ('base_typeattr_745', {'read', 'open'}),
        ('init', 'property_type', 'file'): ('base_typeattr_745', {'read', 'write', 'create', 'setattr', 'append', 'unlink', 'rename', 'open'})}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def reduce_policy(raw):
    for name, pin in PINS.items():
        require(sha(raw[name]) == pin, 'unreviewed policy ' + name)
    lines = {key: blob.decode().splitlines() for key, blob in raw.items()}
    sets = Members(lines)
    removed, narrowed, permissive, output = [], [], [], {}
    for name, source in lines.items():
        new = []
        for number, line in enumerate(source, 1):
            if line.startswith('(typepermissive '):
                permissive.append(line.split()[1][:-1])
                continue
            if name == EXT and line.startswith(('(allow ', '(allowx ')):
                actors = line.split()[1:3]
                if (any(a.startswith(('phhsu_', 'vndk_detect')) for a in actors)
                        or actors[0] == 'system_app' or number in RETIRE):
                    removed.append({'line': number, 'rule': line})
                    continue
            if name == PLAT and line.startswith(('(allow domain self (process ', '(allow dumpstate property_type (file ', '(allow init property_type (file ')):
                sub, obj, kind, perms = parse_rule(line, 'allow')
                denied, cut = CUTS[sub, obj, kind]
                target = sub if obj == 'self' else obj
                sym = 'liquid_a12_' + sub
                require(cut < perms and sets.get(target) & sets.get(denied), 'unexpected CIL intersection')
                new.extend([f'(typeattribute {sym})',
                            f'(typeattributeset {sym} (and ({target}) (not ({denied}))))',
                            f'(expandtypeattribute ({sym}) true)'])
                a, b = (sym, obj) if obj == 'self' else (sub, sym)
                new.append(f'(allow {sub} {obj} ({kind} ({" ".join(sorted(perms-cut))})))')
                new.append(f'(allow {a} {b} ({kind} ({" ".join(sorted(cut))})))')
                narrowed.append({'symbol': sym, 'line': number, 'original': target,
                                 'excluded': sorted(sets.get(target) & sets.get(denied)), 'rights': sorted(cut)})
                continue
            new.append(line)
        protected = ('(neverallow', '(constrain', '(mlsconstrain', '(typetransition', '(validatetrans', '(mlsvalidatetrans')
        require([s for s in source if s.startswith(protected)] == [s for s in new if s.startswith(protected)], 'constraint changed')
        output[name] = new
    require(sorted(permissive) == ['phhsu_daemon', 'su', 'tkcore', 'ueventd'] and len(narrowed) == 3, 'policy shape')
    after = Members(output)
    for cap in narrowed:
        require(after.get(cap['symbol']) == sets.get(cap['original']) - set(cap['excluded']), 'grant expansion')
    return {n: ('\n'.join(v) + '\n').encode() for n, v in output.items()}, {
        'removed_permissive': permissive, 'removed_system_ext_grants': removed, 'restricted': narrowed}


def compile_strict(root):
    return sp.run(['secilc', '-m', '-M', 'true', '-G', '-c', '30', '-o', '/dev/null', '-f', '/dev/null', PLAT, EXT],
                  cwd=root, text=True, capture_output=True, timeout=180)


def test_policy():
    import tempfile
    from prepare_candidate import BASE, STORE
    raw = {name: sp.run(['debugfs', '-R', 'cat /' + name, BASE], capture_output=True, check=True).stdout for name in PINS}
    with tempfile.TemporaryDirectory(dir=STORE) as dest:
        out, log = reduce_policy(raw)
        for name, data in out.items():
            file = Path(dest) / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        result = compile_strict(dest)
        print('removed', len(log['removed_system_ext_grants']), 'restricted', log['restricted'])
        print('strict platform-only', result.returncode, result.stderr[:1800])
        require(result.returncode == 0 and not result.stderr, 'policy rejected')
        # Negative control: put one known invalid PHH grant back in a disposable copy.
        with (Path(dest) / EXT).open('ab') as stream:
            stream.write(b'(allow system_app default_prop (property_service (set)))\n')
        bad = compile_strict(dest)
        require(bad.returncode != 0 and 'neverallow check failed' in bad.stderr, 'negative control failed')
        print('negative control rejected')


if __name__ == '__main__':
    test_policy()
