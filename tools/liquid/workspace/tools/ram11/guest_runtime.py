"""Reproduce guest-15 and exercise an isolated ARM32 startup fix in RAM.

WSL: python3 -B tools/ram11/guest_runtime.py
No Android boot image generation, physical transport, disk or network. No policy
edits. The separate load check runs last, not during the Binder client test.
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp

import vexpress_sp804 as base

g = base.g
check = g.check
KERNEL = 'd7ca43c4e832495cf675353794350224d4925997dec0e52d0e3aa3a7eda1451a'
POLICY = g.ROOT/'audit/liquid-a11-policy-01/policy.bin'
POLICY_ID = 'a8b3657a3aa8e79de9a74781e3766871b5087abd9e3b0309de8d2f37d08b8b46'
EXTENDED = '48ed880d54657b48740e9a1ac51b90463d50b4e7fdb797fc636530e5cd225b78'
TAG = 'A18001'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def controls():
    base.controls()
    base.config_check()
    check(g.sha(Path(base.__file__))=='9c421ac763f3ed1a195d9088addc6a04210285679e75cc666a45dcacd3cd407d','guest launcher drift')
    m=json.loads((base.REPORT/'build.json').read_text())
    check(g.sha(base.Z)==m['kernel']==KERNEL and g.sha(base.CFG)==m['config'] and g.sha(g.RD)==m['ramdisk'] and m['modpost']==0,'guest identity')
    check(g.sha(POLICY)==POLICY_ID,'policy drift')
    blob=sp.run(['debugfs','-R','cat /vendor/etc/selinux/precompiled_sepolicy',g.ROOT/'out/liquid-a11-offline-03/system.raw.img'],capture_output=True,timeout=35,check=True).stdout
    check(sha(blob)==POLICY_ID,'policy not identical to 03')
    data,tag=base.ramdisk(18000)
    check(sha(data)==EXTENDED and tag=='A15018','baseline drift')
    return data,tag


# Guest only. The actual Android ueventd rule is 0666, root:root. The isolated
# fixture needs only root and the group of the service started as 1000:1000.
SINK = r"""int sink = open("/dev/null", O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    struct stat st;
    if (sink < 0 || fstat(sink, &st) || !S_ISCHR(st.st_mode) || st.st_rdev != makedev(1,3) ||
        st.st_uid || st.st_gid || (st.st_mode & 07777) != 0600 || st.st_nlink != 1 ||
        fchown(sink, 0, 1000) || fchmod(sink, 0660) || fstat(sink, &st) ||
        st.st_uid || st.st_gid != 1000 || (st.st_mode & 07777) != 0660) {
        note("manager=sink_error"); recover();
    }
    note("null_metadata=1");"""

# An isolated second run checks only kernel policy parsing. No policy load on the
# host, no transition to permissive, no new grants. Failures stay failures.
LOAD = r"""
extern const unsigned char policy_start[], policy_end[];
static void check_load(void) {
    char value[32];
    if (get_text("/sys/fs/selinux/enforce", value, sizeof(value)) || value[0] != '1') recover();
    note("preload_enforcing=1");
    if (get_text("/sys/fs/selinux/policyvers", value, sizeof(value))) recover();
    note("policyvers=%d", atoi(value));
    if (atoi(value) < 30) recover();
    int fd = open("/sys/fs/selinux/load", O_WRONLY | O_CLOEXEC);
    if (fd < 0) { note("policy_open_error=%d", errno); recover(); }
    size_t size = (size_t)(policy_end - policy_start);
    ssize_t n = write(fd, policy_start, size);
    int err = errno;
    close(fd);
    if (n != (ssize_t)size) { note("policy_load_error=%d", n < 0 ? err : 0); recover(); }
    note("policy_bytes=%zu",size);
    if (get_text("/sys/fs/selinux/enforce", value, sizeof(value)) || value[0] != '1') recover();
    note("postload_enforcing=1");
    recover();
}
"""


def replace(src,old,new):
    check(src.count(old)==1,'guest source drift: '+old[:40]);return src.replace(old,new)


def compile_init(policy=False):
    code=(g.ROOT/'tools/ram11/init.c').read_text()
    if policy:
        code=replace(code,'int main(void) {',LOAD+'\nint main(void) {')
        code=replace(code,'int logfd = log_socket();','if (!sel) check_load(); else recover();\n    int logfd = log_socket();')
        code+='\n__asm__(".pushsection .rodata\\n.balign 4\\npolicy_start:\\n.incbin \\"'+str(POLICY)+'\\"\\npolicy_end:\\n.popsection");\n'
    else:
        for a,b in [('start < 40000 ? start + 5000 : 45000','start < 27000 ? start + 18000 : 45000'),('attempt < 101','attempt < 361'),('attempt == 100','attempt == 360'),('int sink = open("/dev/null", O_RDWR | O_CLOEXEC);',SINK),('manager_checks();','''manager_checks();
        int nullfd = open("/dev/null", O_RDWR | O_NOFOLLOW | O_CLOEXEC);
        if (nullfd < 0) _exit(123);
        close(nullfd);
        note("system_null=1");'''),('int ok = WIFEXITED(status)', '''if (!strcmp(name, "service")) {
                unsigned count;
                if (sscanf(result, "Found %u services:", &count) == 1) note("service_count=%u", count);
            }
            int ok = WIFEXITED(status)'''),('"manager: [");','"manager: [android.os.IServiceManager]");')]:
            code=replace(code,a,b)
    cc,=Path('/usr/bin').glob('arm-linux-*-gcc')
    with os.fdopen(os.memfd_create('ram-only-pid1',0),'w+b') as f:
        sp.run([cc,'-static','-Os','-s','-Wall','-Wextra','-Werror','-DRUN_TAG="'+TAG+'"','-x','c','-','-o','/proc/self/fd/'+str(f.fileno())],pass_fds=(f.fileno(),),input=code.encode(),check=True,timeout=45)
        f.seek(0);binary=f.read()
    check(binary[:6]==b'\x7fELF\x01\x01' and binary[18:20]==b'\x28\x00','ARM32 init')
    check(binary.count(POLICY.read_bytes())==int(policy),'embedded policy mismatch')
    return binary


def ramdisk(pid):
    # Byte-preserve every other cpio entry, including all original device modes.
    src=gzip.decompress(g.RD.read_bytes());pos=0;seen=set()
    while True:
        head=bytearray(src[pos:pos+110]);check(head[:6]==b'070701','newc magic')
        size=int(head[54:62],16);n=int(head[94:102],16);start=(pos+110+n+3)&~3
        name=src[pos+110:pos+109+n].decode().removeprefix('./');end=(start+size+3)&~3
        check(name not in seen and end<=len(src),'cpio geometry');seen.add(name)
        if name=='init':
            check(sha(src[start:start+size])=='46a86d774706aaaba2182b0388a4a92f9af2b48e04cd1c39883c0824fd6d887f','baseline init')
            head[54:62]=('%08x'%len(pid)).encode()
            result=src[:pos]+bytes(head)+src[pos+110:start]+pid+bytes(-len(pid)%4)+src[end:]
        if name=='TRAILER!!!':break
        pos=end
    check('init' in seen and not any(src[end:]),'cpio trailer')
    result+=bytes(-len(result)%512)
    listing=sp.check_output(['cpio','-it','--quiet'],input=result,timeout=15).decode().splitlines()
    check(set(listing)==seen-{'TRAILER!!!'} and len(listing)==len(seen)-1,'cpio readback')
    return gzip.compress(result,mtime=0)


def run(out,label,rd,tag):
    with os.fdopen(os.memfd_create('vexpress-ram-only',0),'w+b') as f:
        f.write(rd);f.flush();f.seek(0)
        args=['qemu-system-arm','-machine','vexpress-a9','-cpu','cortex-a9','-m','512M','-smp','2','-accel','tcg','-nic','none','-audio','none','-display','none','-monitor','none','-serial','stdio','-no-reboot','-kernel',str(base.Z),'-initrd','/proc/self/fd/'+str(f.fileno()),'-append','console=ttyAMA0,115200 rdinit=/init loglevel=7 panic=3 enforcing=1']
        try:
            proc=sp.run(args,pass_fds=(f.fileno(),),stdin=sp.DEVNULL,capture_output=True,timeout=80)
            rc,raw=proc.returncode,proc.stdout
        except sp.TimeoutExpired as exc:rc,raw=124,exc.stdout or b''
    text=raw.decode(errors='replace').replace('\r','')
    marks=base.console_markers(text,tag)
    more=re.findall(r'RAM11-'+tag+r' ((?:null_metadata|system_null|service_count|policyvers|policy_bytes|policy_open_error|policy_load_error|preload_enforcing|postload_enforcing)=[0-9]{1,9})$',text,re.M)
    faults=re.findall(r'LIQUIDFAULT: pc_vma=\S+ (linker|servicemanager|lib[a-zA-Z0-9_+.]+)',text)
    panic=any(v in text for v in ['Oops:', 'Kernel panic','kernel BUG'])
    issues=[l.split('SELinux: ',1)[1][:135] for l in text.splitlines() if 'SELinux: ' in l and re.search(r'(unknown|invalid|denied|failed|not defined|unrecognized|policy version|policy capability|loading policy)',l,re.I)]
    common=rc==0 and not panic and all(marks.count(k)==1 for k in ['begin','return=bootloader','selinuxfs=1']) and 'storage=unexpected' not in marks
    startup=common and not faults and 'LIQUIDFAULT:' not in text and all(marks.count(k)==1 for k in ['binder=8 hw=8 vnd=8','binder_metadata=1','urandom_metadata=1','enforcing=yes','system_binder_access=ok','system_urandom=denied','system_status_access=ok','system_context_read=1','sh=1 status=0','toybox=1 status=0']) and any(k in marks for k in ['entropy=ready','entropy=delayed']) and not any(k.startswith(('manager_exit','manager_signal','manager_status','manager=')) for k in marks) and all(more.count(k)==1 for k in ['null_metadata=1','system_null=1']) and any(k.startswith('service=') and k.endswith(' status=0') for k in marks)
    registered=startup and 'service=1 status=0' in marks and 'done=003F' in marks and any(re.fullmatch('service_count=[1-9][0-9]*',v) for v in more)
    policy_ok=common and all(k in more for k in ['preload_enforcing=1','policy_bytes='+str(POLICY.stat().st_size),'postload_enforcing=1'])
    record=dict(scope='Isolated VExpress only. Policy-load and service runs are independent. Not a complete Android boot.',label=label,ramdisk=sha(rd),kernel=KERNEL,tool_sha256=g.sha(Path(__file__)),policy_input=POLICY_ID if label=='policy' else None,rc=rc,panic=panic,markers=marks,extra=more,fault_module=faults,selinux_messages=issues[:10],manager_startup_observed=startup,service_probe_pass=registered,policy_load_verified=policy_ok,hardware=False,deployment_approved=False)
    with (out/(label+'.json')).open('x') as stream:json.dump(record,stream,indent=2);stream.write('\n')
    print(label,rc,marks,more,faults,issues[:3],flush=True)
    return record


def main():
    rd,tag=controls()
    fixed=ramdisk(compile_init());policy=ramdisk(compile_init(True))
    out=next(g.AUDIT/('guest-%d'%i) for i in range(18,60) if not os.path.lexists(g.AUDIT/('guest-%d'%i)))
    check(out.resolve()==out,'unsafe output');out.mkdir();print(out,flush=True)
    policy_record=run(out,'policy',policy,TAG)
    repro=run(out,'control',rd,tag)
    corrected=run(out,'fixed',fixed,TAG)
    controls()
    check(repro['fault_module']==['linker'] and 'manager_signal=11' in repro['markers'],'control did not reproduce')
    check(corrected['manager_startup_observed'],'startup regression')
    check(policy_record['policy_load_verified'],'kernel policy acceptance not verified')
    check(corrected['service_probe_pass'],'registration NOT proven by startup; inspect client count')


if __name__=='__main__':main()
