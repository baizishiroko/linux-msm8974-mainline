#!/usr/bin/env python3
"""Offline packer & verifier for LIQUID r43 boot images. Never touches any device."""
import gzip
import json
import os
import shutil
import struct
import subprocess as sp
import sys
from pathlib import Path

TOOLS = Path('/root/liquid-mainline/linux/tools/liquid/workspace/tools')
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / 'upgrade612'))
from pack_boot import pack_image, parse_image  # noqa: E402
from mainline.check_carveouts import inspect  # noqa: E402

B = Path('/root/liquid-mainline/build-a12-r5')
K = Path('/root/liquid-mainline/linux')
STAGE = Path(__file__).resolve().parent / 'stage'
SRC_LQ_INIT = Path(__file__).resolve().parent / 'lq_init.c'
STAGE = STAGE

WORK = Path('/root/r43_build')
OUT_LOCAL = Path('/root/r43_out')
FINAL_DIR = Path('/tmp/lq_r45_packed')
QCDT = Path('/root/lq-work/r36/qcdt.img')

WORK.mkdir(parents=True, exist_ok=True)
OUT_LOCAL.mkdir(parents=True, exist_ok=True)


def run(cmd, **kw):
    return sp.run(cmd, check=True, **kw)


def out(cmd):
    return sp.check_output(cmd, text=True, stderr=sp.DEVNULL).strip()


def require(cond, msg):
    if not cond:
        raise RuntimeError('ASSERT FAILED: ' + msg)


# 0. Record r42 state to prove untouched
r42_files = sorted(Path('/mnt/c/liq-audit/flash-newdev').glob('*r42*.img'))
r42_before = {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in r42_files}

# 1. Compile static /lq_init
lq_init_bin = WORK / 'lq_init'
run(['arm-linux-gnueabihf-gcc', '-static', '-Os', '-Wall', '-Wextra',
     '-o', str(lq_init_bin), str(SRC_LQ_INIT)])
lq_init_bytes = lq_init_bin.read_bytes()
require(lq_init_bytes[:4] == b'\x7fELF' and lq_init_bytes[4] == 1, 'lq_init not ELF32')
require(struct.unpack_from('<H', lq_init_bytes, 18)[0] == 40, 'lq_init not ARM')
require(b'/lib/ld-' not in lq_init_bytes[:2048], 'lq_init not static')

# Syntax-check shell scripts
shell_map = [
    ('stg_usb_sh', 'liquid-usb-setup.sh', 0o100755),
    ('stg_ka_sh', 'liquid-keepawake.sh', 0o100755),
    ('stg_ser_sh', 'liquid-serial-shell.sh', 0o100755),
]
for _, name, _ in shell_map:
    run(['sh', '-n', str(STAGE / name)])

# 2. Build newc cpio
def newc_entry(name, data, mode, ino, is_dir=False, nlink=1):
    if not name.startswith('./') and name not in ('.', 'TRAILER!!!'):
        name = './' + name
    nb = name.encode('ascii') + b'\0'
    fields = [
        b'070701',
        f'{ino:08x}'.encode(),
        f'{mode:08x}'.encode(),
        f'{0:08x}'.encode(),
        f'{0:08x}'.encode(),
        f'{nlink:08x}'.encode(),
        f'{0:08x}'.encode(),
        f'{len(data):08x}'.encode(),
        f'{0:08x}'.encode(),
        f'{0:08x}'.encode(),
        f'{0:08x}'.encode(),
        f'{0:08x}'.encode(),
        f'{len(nb):08x}'.encode(),
        f'{0:08x}'.encode(),
    ]
    hdr = b''.join(fields)
    assert len(hdr) == 110
    blob = hdr + nb
    blob += b'\0' * ((4 - (len(blob) % 4)) % 4)
    blob += data
    blob += b'\0' * ((4 - (len(blob) % 4)) % 4)
    return blob


cpio_parts = []
ino = 1
for d in ('.', 'dev', 'proc', 'sys', 'p12', 'p15', 'root'):
    nlink = 2 if d != '.' else 2
    cpio_parts.append(newc_entry(d, b'', 0o40755, ino, True, nlink))
    ino += 1

files_in_cpio = {
    'lq_init': (lq_init_bytes, 0o100755),
    'init': (lq_init_bytes, 0o100755),
    'stg_usb_rc': ((STAGE / 'init.usb.configfs.rc').read_bytes(), 0o100644),
    'stg_usb_sh': ((STAGE / 'liquid-usb-setup.sh').read_bytes(), 0o100755),
    'stg_ka_sh': ((STAGE / 'liquid-keepawake.sh').read_bytes(), 0o100755),
    'stg_guard_sh': ((STAGE / 'liquid-usb-guard.sh').read_bytes(), 0o100755),
    'stg_ser_sh': ((STAGE / 'liquid-serial-shell.sh').read_bytes(), 0o100755),
    'stg_rc': ((STAGE / 'liquid-msm8974.rc').read_bytes(), 0o100644),
}
# also /sbin/init for fallback
cpio_parts.append(newc_entry('sbin', b'', 0o40755, ino, True, 2))
ino += 1
files_in_cpio['sbin/init'] = (lq_init_bytes, 0o100755)

for name, (data, mode) in files_in_cpio.items():
    cpio_parts.append(newc_entry(name, data, mode, ino, False, 1))
    ino += 1
cpio_parts.append(newc_entry('TRAILER!!!', b'', 0, 0, False, 1))
cpio_raw = b''.join(cpio_parts)
cpio_raw += b'\0' * ((512 - (len(cpio_raw) % 512)) % 512)
rd_gz = gzip.compress(cpio_raw, mtime=0)
require(b'TRAILER!!!' in gzip.decompress(rd_gz), 'cpio missing trailer')
rd_path = WORK / 'ramdisk-r43.gz'
rd_path.write_bytes(rd_gz)
print(f'initramfs: cpio={len(cpio_raw)}B gz={len(rd_gz)}B')


def parse_newc(raw):
    entries = {}
    pos = 0
    while pos < len(raw):
        magic = raw[pos:pos + 6]
        if magic != b'070701':
            if raw[pos:pos + 1] == b'\0':
                pos += 4
                continue
            raise RuntimeError(f'bad cpio magic at {pos}: {magic!r}')
        hdr = raw[pos:pos + 110]
        fsize = int(hdr[54:62], 16)
        nsize = int(hdr[94:102], 16)
        mode = int(hdr[14:22], 16)
        name_start = pos + 110
        name = raw[name_start:name_start + nsize - 1].decode('utf-8')
        data_start = name_start + nsize
        data_start = (data_start + 3) & ~3
        data = raw[data_start:data_start + fsize]
        pos = (data_start + fsize + 3) & ~3
        if name == 'TRAILER!!!':
            break
        clean = name[2:] if name.startswith('./') else name
        entries[clean] = (data, mode)
    return entries


parsed = parse_newc(gzip.decompress(rd_gz))
for name, (data, mode) in files_in_cpio.items():
    require(parsed[name][0] == data, f'cpio mismatch for {name}')


def find_nodes(dtb, pred):
    found = []
    def walk(node):
        for child in out(['fdtget', '-l', str(dtb), node]).splitlines():
            p = (node.rstrip('/') + '/' + child)
            try:
                compat = out(['fdtget', '-t', 's', str(dtb), p, 'compatible'])
            except Exception:
                compat = ''
            name = child.lower()
            if pred(p, name, compat):
                found.append((p, compat))
            walk(p)
    walk('/')
    return found


# 3. DTB & cmdline per image
common_tail = (
    'console=lqram msm.vram=64m cma=256m vt.global_cursor_default=0 consoleblank=0 '
    'firmware_class.path=/vendor/firmware androidboot.lqgpu=1 '
    'root=/dev/mmcblk0p12 rootwait rootflags=noload ro '
    'init=/init rdinit=/lq_init androidboot.hardware=qcom '
    'androidboot.selinux=permissive enforcing=0 clk_ignore_unused regulator_ignore_unused '
    'printk.devkmsg=on audit=0 '
)

images = [
    (
        'daily-r43-adb.img',
        'g_serial.enable=0 ' + common_tail.replace('console=lqram', 'console=lqram maxcpus=4') +
        'reboot=w panic=0 liquid_rescue.persistent=1 liquid_rescue.rescue_seconds=0 liquid.build=r45d1',
        False,
    ),
    (
        'trial-r43-serial.img',
        'androidboot.liquid_serial=1 ' + common_tail.replace('console=lqram', 'console=lqram console=ttyGS0 maxcpus=4') +
        'reboot=w panic=10 liquid_rescue.rescue_seconds=600 liquid_rescue.disarm_on_boot=1 liquid.build=r45s1',
        True,
    ),
]

# Get _edata and _kernel_bss_size from compressed vmlinux
nm_txt = out(['arm-linux-gnueabihf-nm', str(B / 'arch/arm/boot/compressed/vmlinux')])
syms = {}
for line in nm_txt.splitlines():
    parts = line.split()
    if len(parts) == 3:
        syms[parts[2]] = int(parts[0], 16)
edata = syms['_edata']
require('_kernel_bss_size' in syms, 'missing _kernel_bss_size')

zimage = (B / 'arch/arm/boot/zImage').read_bytes()
image_size = (B / 'arch/arm/boot/Image').stat().st_size
require(len(zimage) <= edata, f'zImage size {len(zimage)} exceeds _edata {edata:#x}')
print(f'zImage size={len(zimage):#x}, _edata={edata:#x}, Image size={image_size:#x}')

images.append((
    'trial-r45-adb.img',
    'g_serial.enable=0 ' + common_tail.replace('console=lqram', 'console=lqram maxcpus=4') +
    'reboot=w panic=5 liquid_rescue.rescue_seconds=420 liquid_rescue.disarm_on_boot=1 liquid.build=r45a1',
    False,
))

results = []
for fname, cmdline, is_serial in images:
    cb = cmdline.encode('ascii')
    require(len(cb) < 512, f'{fname} cmdline too long: {len(cb)}')
    if not is_serial:
        require('ttyGS0' not in cmdline and 'liquid_serial' not in cmdline, 'adb image has serial flag')
        require('g_serial.enable=0' in cmdline, 'adb image needs g_serial.enable=0')
        if 'persistent=1' in cmdline:
            require('liquid_rescue.persistent=1' in cmdline and 'liquid_rescue.disarm_on_boot=1' not in cmdline, 'daily persistent flags')
        else:
            require('rescue_seconds=420' in cmdline and 'liquid_rescue.disarm_on_boot=1' in cmdline, 'adb trial rescue flags')
    else:
        require('console=ttyGS0' in cmdline and 'androidboot.liquid_serial=1' in cmdline, 'serial flags')
        require('liquid_rescue.persistent=1' not in cmdline and 'rescue_seconds=600' in cmdline, 'trial rescue flags')
        require('g_serial.enable=0' not in cmdline, 'trial disables g_serial')

    dtb_path = OUT_LOCAL / (fname.replace('.img', '') + '.dtb')
    shutil.copyfile(B / 'arch/arm/boot/dts/qcom/qcom-msm8974-liquid-bringup.dtb', dtb_path)

    for key, kind, val in (
        ('bootargs', 's', cmdline),
        ('linux,initrd-start', 'x', f'{0x02000000:x}'),
        ('linux,initrd-end', 'x', f'{0x02000000 + len(rd_gz):x}'),
    ):
        run(['fdtput', '-t', kind, str(dtb_path), '/chosen', key, val])
        got = out(['fdtget', '-t', kind, str(dtb_path), '/chosen', key])
        require(got == val, f'{fname} chosen {key} mismatch: {got!r} != {val!r}')

    # Enable GPU and GPU SMMU nodes
    gpu_nodes = find_nodes(dtb_path, lambda p, n, c: ('adreno' in c.lower() or 'kgsl' in c.lower() or (n.startswith('gpu@') and 'soc' in p)))
    smmu_nodes = find_nodes(dtb_path, lambda p, n, c: 'smmu' in c.lower())
    # Fallback known bringup gpu node if compatible search missed
    if not gpu_nodes:
        for child in out(['fdtget', '-l', str(dtb_path), '/soc']).splitlines():
            if 'gpu' in child.lower() or 'kgsl' in child.lower():
                p = '/soc/' + child
                try:
                    compat = out(['fdtget', '-t', 's', str(dtb_path), p, 'compatible'])
                    if 'gpu' in compat.lower() or 'adreno' in compat.lower():
                        gpu_nodes.append((p, compat))
                except Exception:
                    pass
    require(len(gpu_nodes) >= 1, f'{fname} no GPU node found')
    require(len(smmu_nodes) >= 1, f'{fname} no SMMU node found')
    for p, c in gpu_nodes + smmu_nodes:
        run(['fdtput', '-t', 's', str(dtb_path), p, 'status', 'okay'])
        st = out(['fdtget', '-t', 's', str(dtb_path), p, 'status'])
        require(st == 'okay', f'status not okay for {p}')
    print(f'{fname} enabled GPU nodes={[p for p, _ in gpu_nodes]}, SMMU={[p for p, _ in smmu_nodes]}')

    # Check touchscreen LEVEL_LOW irq in DTB
    ts_nodes = find_nodes(dtb_path, lambda p, n, c: n == 'touchscreen@4a' or 'maxtouch' in c.lower())
    require(len(ts_nodes) >= 1, 'touchscreen node not found')
    ts_irq = out(['fdtget', '-t', 'x', str(dtb_path), ts_nodes[0][0], 'interrupts']).split()
    require(ts_irq == ['3d', '8'], f'touch IRQ not LEVEL_LOW: {ts_irq} at {ts_nodes[0][0]}')

    carve = inspect(dtb_path)
    require(carve['coverage_passed'] is True, f'{fname} carveout check failed')

    dtb_bytes = dtb_path.read_bytes()
    require(struct.unpack('>I', dtb_bytes[:4])[0] == 0xD00DFEED, 'bad DTB magic')
    appended = zimage.ljust(edata, b'\0') + dtb_bytes
    require(appended[edata:edata + 4] == b'\xd0\x0d\xfe\xed', 'appended DTB not at _edata')
    require(struct.unpack('>I', appended[edata + 4:edata + 8])[0] == len(dtb_bytes), 'appended DTB totalsize mismatch')
    require(len(appended) == edata + len(dtb_bytes), 'appended length mismatch')

    # Physical layout non-overlap & relocation convergence checks
    kern_lo, kern_hi = 0x8000, 0x8000 + image_size
    tags_lo, tags_hi = 0x01E00000, 0x01E00000 + len(dtb_bytes)
    rd_lo, rd_hi = 0x02000000, 0x02000000 + len(rd_gz)
    # Relocated decompressor size incl. bss/stack/malloc + 16k pad
    rel_end = 0x03000000 + edata + syms['_kernel_bss_size'] + 65536 + 65536 + 16384
    assert kern_hi < tags_lo, f'kernel end {kern_hi:#x} overlaps DTB copy {tags_lo:#x}'
    assert tags_hi < rd_lo, f'DTB copy end {tags_hi:#x} overlaps ramdisk {rd_lo:#x}'
    assert rd_hi < 0x03000000, f'ramdisk end {rd_hi:#x} overlaps reloc decompressor 0x03000000'
    assert rel_end < 0x05D00000, f'reloc decompressor end {rel_end:#x} overlaps carveout 0x05d00000'
    # Second loop convergence: r4(0x8000) + r9 <= new_pos(0x03000000) so bls wont_overwrite hits
    # and first loop must relocate because r4 + r9 > wont_overwrite (~r6 initial ~0xa93800)
    r9_est = image_size + max(0, syms['_kernel_bss_size'] - (edata - 0x6000))
    require(0x8000 + r9_est <= 0x03000000, 'second loop would relocate again (infinite loop!)')
    # Check QCDT
    qcdt = QCDT.read_bytes()
    require(qcdt[:4] == b'QCDT', 'bad QCDT magic')
    qcdt_ver, qcdt_count = struct.unpack_from('<II', qcdt, 4)
    require(qcdt_ver == 2 and 1 <= qcdt_count <= 16 and len(qcdt) >= 12 + qcdt_count * 32, f'bad QCDT v2 header ver={qcdt_ver} count={qcdt_count} len={len(qcdt)}')
    require(tags_lo + len(qcdt) < rd_lo, 'QCDT at tags_addr overlaps ramdisk')

    app_path = WORK / (fname + '.kernel')
    app_path.write_bytes(appended)
    out_img = OUT_LOCAL / fname
    # dt_size must stay 0 so aboot normal-flash boot uses the appended DTB,
    # just like fastboot boot. Embedding QCDT makes flashed boots fail DTB lookup.
    empty_dt = WORK / 'empty-dt.bin'
    empty_dt.write_bytes(b'')
    pack_image(
        kernel_path=app_path,
        ramdisk_path=rd_path,
        dt_path=empty_dt,
        output_path=out_img,
        cmdline=cmdline,
        kernel_addr=0x8000,
        ramdisk_addr=0x02000000,
        tags_addr=0x01E00000,
        page_size=2048,
        board_name='liquid-msm8974',
    )
    require(out_img.stat().st_size < 16 * 1024 * 1024, f'{fname} exceeds 16MiB')

    # Round-trip verification
    h, parts = parse_image(out_img)
    require(h['id_matches_payload'] is True, f'{fname} header id mismatch')
    require(h['cmdline'] == cmdline, f'{fname} header cmdline mismatch')
    require(parts[0] == appended and parts[1] == rd_gz and parts[2] == b'' and parts[3] == b'' and h['dt_size'] == 0, f'{fname} payload mismatch (dt_size must be 0)')
    require(h['kernel_addr'] == 0x8000 and h['ramdisk_addr'] == 0x02000000 and h['tags_addr'] == 0x01E00000, 'header addrs')

    # Extract appended DTB from image kernel payload and verify /chosen
    k_back = parts[0]
    dtb_from_k = k_back[edata:]
    dtb_back_path = OUT_LOCAL / (fname + '.verify.dtb')
    dtb_back_path.write_bytes(dtb_from_k)
    require(out(['fdtget', '-t', 's', str(dtb_back_path), '/chosen', 'bootargs']) == cmdline, 'embedded dtb bootargs mismatch')
    istart = int(out(['fdtget', '-t', 'x', str(dtb_back_path), '/chosen', 'linux,initrd-start']), 16)
    iend = int(out(['fdtget', '-t', 'x', str(dtb_back_path), '/chosen', 'linux,initrd-end']), 16)
    require(istart == 0x02000000 and iend == 0x02000000 + len(rd_gz), 'embedded dtb initrd range mismatch')
    for p, _ in gpu_nodes + smmu_nodes:
        require(out(['fdtget', '-t', 's', str(dtb_back_path), p, 'status']) == 'okay', f'embedded dtb {p} not okay')

    # Verify ramdisk from packed image
    rd_entries = parse_newc(gzip.decompress(parts[1]))
    require(rd_entries['lq_init'][0] == lq_init_bytes, 'packed lq_init mismatch')
    for k_name, src_name, _ in [
        ('stg_usb_rc', 'init.usb.configfs.rc', 0o100644),
        ('stg_usb_sh', 'liquid-usb-setup.sh', 0o100755),
        ('stg_ka_sh', 'liquid-keepawake.sh', 0o100755),
        ('stg_guard_sh', 'liquid-usb-guard.sh', 0o100755),
        ('stg_ser_sh', 'liquid-serial-shell.sh', 0o100755),
        ('stg_rc', 'liquid-msm8974.rc', 0o100644),
    ]:
        require(rd_entries[k_name][0] == (STAGE / src_name).read_bytes(), f'packed {k_name} mismatch')

    print(f'VERIFIED {fname}: size={h["image_size"]} cmdline_len={len(cb)} initrd_end={iend:#x} rel_end={rel_end:#x}')
    results.append({'file': fname, 'size': h['image_size'], 'cmdline': cmdline, 'gpu_nodes': [p for p, _ in gpu_nodes]})

# Verify git diff --check clean
run(['git', '-C', str(K), 'diff', '--check'])

# Verify r42 untouched before publishing r43
for path_s, st in r42_before.items():
    p = Path(path_s)
    require((p.stat().st_size, p.stat().st_mtime_ns) == st, f'r42 file modified: {p}')

# Publish only the two r43 images into new r43 dir (never overwrite r42)
FINAL_DIR.mkdir(parents=True, exist_ok=True)
for r in results:
    src = OUT_LOCAL / r['file']
    dst = FINAL_DIR / r['file']
    tmp_dst = FINAL_DIR / (r['file'] + '.tmp')
    shutil.copyfile(src, tmp_dst)
    os.replace(tmp_dst, dst)
    h2, _ = parse_image(dst)
    require(h2['id_matches_payload'] is True and h2['cmdline'] == r['cmdline'], 'final copy verify failed')

for path_s, st in r42_before.items():
    p = Path(path_s)
    require((p.stat().st_size, p.stat().st_mtime_ns) == st, f'r42 file modified after publish: {p}')

(FINAL_DIR / 'r43-build.json').write_text(json.dumps(results, indent=2) + '\n', encoding='utf-8')
print('ALL_R43_OFFLINE_CHECKS_PASSED')
for r in results:
    p = FINAL_DIR / r['file']
    print(f'  {p} ({p.stat().st_size} bytes)')
