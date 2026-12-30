"""Restrict the pinned LIQUID API-30 policy offline. No phone or live policy operations.

Run in WSL: python3 -B tools/liquid_policy.py. Only a strict, verified policy
bundle is exported. An image, vendor hashes, and boot configuration are separate.
"""
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import os
import re
import struct
import subprocess as sp
import tempfile

from repair_liquid_offline import ROOT, SIZE, require, digest

SOURCE = ROOT / 'out/liquid-a11-offline-02/system.raw.img'
IMAGE_SHA = '464d01ada8e01c04f247e1f33bb30751bd4b61b680ad2b3453bc436a9b260fe2'
INPUTS = {
    'system/etc/selinux/plat_sepolicy.cil': '8c7ea5ea30bac8d1206c0ab7a98cd9c8acf37fcca7809d88d2fc5e36e8d20d61',
    'system/etc/selinux/mapping/30.0.cil': '91f9484804f524dd71ee3236cf140f85aa7f4e65c39a33cc460c2955102c6262',
    'system/system_ext/etc/selinux/system_ext_sepolicy.cil': '8032838b637941d54c750e1351b8faeb1a7313f60225898b39cc3f6d601014a8',
    'system/system_ext/etc/selinux/mapping/30.0.cil': '382ffb2cfe37423e8c55a98b18f32cac7949c1d0a67733823b76d258fcb96f7d',
    'vendor/etc/selinux/plat_pub_versioned.cil': '4d933ae9486c06ac26d2cde32340b98a1f2958b23e18124e9dd939605f9a858b',
    'vendor/etc/selinux/vendor_sepolicy.cil': '007c6900e43adfd8fb8a3179e3b332fff8b3d6a0470390b4275907a0d596d59e',
}
BINARY = 'vendor/etc/selinux/precompiled_sepolicy'
RULE = re.compile(r'\((allow|neverallow) ([\w.-]+) ([\w.-]+) \(([\w.-]+) \(([\w. -]+)\)\)\)')


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def load_inputs():
    require(SOURCE.is_file() and SOURCE.resolve()==SOURCE and SOURCE.stat().st_size==SIZE, 'not the offline source')
    source = {}
    for name, expected in INPUTS.items():
        blob = sp.run(['debugfs','-R','cat /'+name,SOURCE],capture_output=True,check=True,timeout=40).stdout
        require(hash_bytes(blob)==expected, 'unrecognized CIL: '+name)
        source[name]=blob.decode('utf-8').splitlines()
        require(encode(source[name])==blob,'CIL line ending mismatch')
    return source


def encode(lines):
    return ('\n'.join(lines)+'\n').encode('utf-8')


def compile_policy(directory, source):
    for name in INPUTS:
        p=directory/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(encode(source[name]))
    return sp.run(['secilc','-m','-M','true','-G','-c','30','-o','policy.bin','-f','/dev/null',*INPUTS],
                  cwd=directory,timeout=150,capture_output=True,text=True,env={**os.environ,'LC_ALL':'C'})


class Members:
    """Resolve only the simple attribute grammar in these six pinned CILs."""
    def __init__(self, source):
        self.types=set(); self.attrs=set(); self.expr=defaultdict(list)
        for lines in source.values():
            for s in lines:
                m=re.fullmatch(r'\(type(attribute)? ([\w.-]+)\)',s)
                if m:
                    (self.attrs if m[1] else self.types).add(m[2])
                elif s.startswith('(typeattributeset '):
                    m=re.fullmatch(r'\(typeattributeset ([\w.-]+) (.+)\)',s)
                    require(m is not None, 'multi-line type set unsupported')
                    self.expr[m[1]].append(m[2])
        require(not self.types & self.attrs and self.expr.keys() <= self.attrs,'bad declarations')

    @lru_cache(None)
    def get(self, name):
        if name in self.types: return frozenset((name,))
        require(name in self.attrs,'unknown type: '+name)
        return frozenset().union(*(self.evaluate(x) for x in self.expr[name]))

    def evaluate(self, text):
        tokens=iter(re.findall(r'[()]|[^()\s]+',text))
        def group():
            op=None; args=[]
            for item in tokens:
                if item==')':break
                if item=='(':args.append(group())
                elif item in ('and','not','all'):
                    require(op is None and not args,'unrecognized expression')
                    op=item
                else:args.append(self.get(item))
            else: raise ValueError('unterminated expression')
            if op is None:return frozenset().union(*args)
            require(len(args)=={'and':2,'not':1,'all':0}[op],'unsupported expression arity')
            if op=='all':return frozenset(self.types)
            if op=='not':return frozenset(self.types)-args[0]
            return args[0]&args[1]
        require(next(tokens)=='(', 'not a type set')
        values=group();require(next(tokens,None) is None,'unexpected tokens')
        return values


def parse_rule(s, kind):
    m=RULE.fullmatch(s)
    require(m is not None and m[1]==kind,'unexpected policy statement')
    return m[2],m[3],m[4],frozenset(m[5].split())


def conflicts(source, sets):
    """Compute actual intersections; one compiler pass can omit duplicate grants."""
    by_class = defaultdict(set)
    bt_xperms = set()
    for lines in source.values():
        for line in lines:
            if line.startswith('(neverallow '):
                rule = parse_rule(line, 'neverallow')
                by_class[rule[2]].add(rule)
            # Never synthesize ioctl grants. A plain ioctl permission with no
            # matching extended restriction would cover even command zero.
            if line.startswith('(allowx ') and '(ioctl unix_stream_socket ' in line:
                a, b = line.split()[1:3]
                for actor in sets.get(a):
                    if (actor == 'bluetooth' if b == 'self' else 'bluetooth' in sets.get(b)):
                        bt_xperms.add(actor)
    table = defaultdict(set)
    uncovered = sets.get('bluetoothdomain') - bt_xperms
    require(uncovered == {'btnvtool','btsnoop','fmhal_service','sapd'}, 'unreviewed Bluetooth scope')
    for path, lines in source.items():
        for idx, line in enumerate(lines):
            if not line.startswith('(allow '):
                continue
            sub, obj, cls, rights = parse_rule(line, 'allow')
            if 'phhsu_daemon' in (sub, obj):
                continue
            if (sub,obj,cls) == ('bluetoothdomain','bluetooth','unix_stream_socket') and 'ioctl' in rights:
                for actor in uncovered:
                    table[path,idx].add((actor,obj,cls,frozenset({'ioctl'})))
            actors = sets.get(sub)
            targets = actors if obj == 'self' else sets.get(obj)
            for rule in by_class.get(cls, ()):
                u, v, _, forbidden = rule
                if rights.isdisjoint(forbidden) or actors.isdisjoint(sets.get(u)):
                    continue
                if obj == 'self' or v == 'self':
                    diagonal = actors & sets.get(u) & targets
                    if not diagonal or (v != 'self' and diagonal.isdisjoint(sets.get(v))):
                        continue
                elif targets.isdisjoint(sets.get(v)):
                    continue
                table[path,idx].add(rule)
    return table


def tighten(source):
    sets=Members(source); denied=conflicts(source,sets)
    require(len(sets.types)==2045 and len(sets.attrs)==2822, 'unexpected policy types')
    require(not any(n.startswith('liquid_cap_') for n in sets.types|sets.attrs),'reserved attribute prefix')
    stats=Counter(); revised={}; check=[]; log=[]
    for name,lines in source.items():
        caps={};defs=[];new=[]
        def restrict(original, subset):
            if original=='self':
                require(subset==frozenset({'self'}),'self target changed');return original
            universe=sets.get(original)
            require(subset and subset<=universe,'attempted grant expansion')
            if subset==universe:return original
            key=(original,subset)
            if key not in caps:
                # Explicit intersection with the source set is mandatory: no
                # new actor or object can acquire rights from a rewritten rule.
                symbol='liquid_cap_'+str(list(INPUTS).index(name))+'_'+str(len(caps))
                members=' '.join(sorted(subset))
                defs.extend(['(typeattribute '+symbol+')',
                    f'(typeattributeset {symbol} (and ({original}) ({members})))',
                    f'(expandtypeattribute ({symbol}) true)'])
                caps[key]=symbol
            return caps[key]
        for i,line in enumerate(lines):
            if line.startswith('(typepermissive '):
                stats['removed_permissive_declarations']+=1;continue
            if line.startswith('(allow ') and 'phhsu_daemon' in line.split()[1:3]:
                stats['retired_daemon_direct_grants']+=1;continue
            if (name,i) not in denied:
                new.append(line);continue
            sub,obj,cls,rights=parse_rule(line,'allow')
            actors=sets.get(sub); targets=sets.get(obj) if obj!='self' else frozenset({'self'})
            # Each source type gets only its original permissions minus the
            # exact forbidden object/permission pairs. Never drop an entire
            # class grant for every member because of a single conflict.
            cuts=defaultdict(set)
            for u,v,_,perms in denied[name,i]:
                overlap=actors & sets.get(u)
                if obj=='self':
                    if v!='self':overlap &= sets.get(v)
                    objects=targets
                else:
                    if v=='self':
                        overlap &= targets
                        require(bool(overlap),'empty diagonal')
                        for actor in overlap:
                            for right in rights & perms:cuts[actor,right].add(actor)
                        continue
                    objects=targets & sets.get(v)
                require(overlap and objects, 'constraint has no concrete overlap')
                for actor in overlap:
                    for right in rights & perms:cuts[actor,right].update(objects)
            grouped=defaultdict(set)
            for right in sorted(rights):
                buckets=defaultdict(set)
                for actor in actors:
                    remaining=targets-cuts.get((actor,right),frozenset())
                    if remaining:buckets[remaining].add(actor)
                for remaining,who in buckets.items():grouped[frozenset(who),remaining].add(right)
            replacement=[]
            for (who,what),perms in sorted(grouped.items(),key=lambda pair:tuple(sorted(pair[1]))+(' '.join(sorted(pair[0][0])),)):
                a=restrict(sub,who);b=restrict(obj,what);flags=' '.join(sorted(perms))
                replacement.append(f'(allow {a} {b} ({cls} ({flags})))')
            removed=sum(len(s) for s in cuts.values())
            require(removed>0, 'empty constraint')
            check.append((actors,targets,rights,cls,cuts,replacement))
            new.extend(replacement);stats['narrowed_grants']+=1;stats['removed_rule_pair_permissions']+=removed
            log.append({'file':name,'line':i+1,'class':cls,'subject':sub,'target':obj,'replacements':len(replacement),'subtractions':removed})
        revised[name]=new+defs
    after=Members(revised)
    require(after.types==sets.types,'type universe changed')
    for name,lines in source.items():
        # Neverallow, extended permissions, type transitions, labels, MLS and
        # all other existing statements must survive byte-for-byte in order.
        protected=lambda seq:[v for v in seq if not v.startswith(('(allow ','(typepermissive ','(typeattribute liquid_cap_','(typeattributeset liquid_cap_','(expandtypeattribute (liquid_cap_'))]
        require(protected(lines)==protected(revised[name]),'non-grant statement changed')
        require(not any(s.startswith('(typepermissive ') for s in revised[name]),'permissive declaration')
    for actors,targets,rights,cls,cuts,replacement in check:
        per_actor={}
        for statement in replacement:
            a,b,k,flags=parse_rule(statement,'allow');require(k==cls and flags<=rights,'class expansion')
            who=after.get(a);what=after.get(b) if b!='self' else frozenset({'self'})
            require(who<=actors and what<=targets,'type expansion')
            for actor in who:
                for flag in flags:
                    require((actor,flag) not in per_actor,'ambiguous split')
                    per_actor[actor,flag]=what
        for actor in actors:
            for flag in rights:
                require(per_actor.get((actor,flag),frozenset())==targets-cuts.get((actor,flag),frozenset()), 'permission delta mismatch')
    require(stats['narrowed_grants']==len(denied) and len(denied)>=177 and stats['removed_permissive_declarations']==7 and stats['retired_daemon_direct_grants']==151,'unexpected change set')
    return revised,dict(stats),log


def build_bundle():
    source=load_inputs();result=ROOT/'audit/liquid-a11-policy-01'
    require(result.resolve()==result and not os.path.lexists(result),'refuse to replace a report')
    with tempfile.TemporaryDirectory(prefix='liquid-policy-',dir=ROOT/'audit') as td:
        work=Path(td);old=compile_policy(work/'base',source)
        require(old.returncode!=0 and old.stderr.count('neverallow check failed')==1108,'baseline did not reproduce')
        print('Strict baseline reproduced',flush=True)
        revised,stats,log=tighten(source);print('Bounded access reductions:',stats,flush=True)
        current=compile_policy(work/'narrowed',revised)
        if current.returncode:
            print('strict result',current.returncode,current.stderr.count('neverallow check failed'),current.stderr[:1400],flush=True)
            raise RuntimeError('strict policy compilation failed; no bundle published')
        binary=(work/'narrowed/policy.bin').read_bytes()
        require(struct.unpack_from('<II',binary)==(0xf97cff8c,8) and binary[8:16]==b'SE Linux' and struct.unpack_from('<I',binary,16)[0]==30,'unexpected output header')
        require(not current.stderr.strip(),'unexpected compiler diagnostics')
        again=compile_policy(work/'repeat',revised)
        require(again.returncode==0 and not again.stderr.strip() and (work/'repeat/policy.bin').read_bytes()==binary,'strict build not reproducible')
        summary={'scope':'Offline compiler and access-set checks only. Not a boot or deployment approval.', 'candidate_source':IMAGE_SHA,'compiler_policy_version':30,'strict_compile_exit':0,'original_diagnostics':1108,'remaining_diagnostics':0,'unchanged_neverallow_lines':sum(l.startswith('(neverallow ') for ls in revised.values() for l in ls),'unchanged_neverallowx_lines':sum(l.startswith('(neverallowx ') for ls in revised.values() for l in ls),'edits':stats,'input_sha256':INPUTS,'revised_sha256':{n:hash_bytes(encode(v)) for n,v in revised.items()},'binary_sha256':hash_bytes(binary),'builder_sha256':digest(Path(__file__)),'device_test':False,'deployment_approved':False}
        dest=work/'narrowed';(dest/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');(dest/'grant-delta.json').write_text(json.dumps(log,indent=2)+'\n');dest.rename(result)
        print('Strict repeat compile OK',summary['binary_sha256'],flush=True)


if __name__=='__main__':build_bundle()
