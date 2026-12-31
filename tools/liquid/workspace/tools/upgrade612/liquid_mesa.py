#!/usr/bin/env python3
"""Build optional FD330 sidecars from the LIQUID Android 12 gralloc and Mesa."""
import argparse
import gzip
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_rescue_boot import read_cpio, write_cpio
from pack_boot import pack_image, parse_image

BINDINGS = {
    'hw/gralloc.lq.so': 'hw/gralloc.default.so',
    'egl/libEGL_lq.so': 'egl/libEGL_swiftshader.so',
    'egl/libGLESv1_CM_lq.so': 'egl/libGLESv1_CM_swiftshader.so',
    'egl/libGLESv2_lq.so': 'egl/libGLESv2_swiftshader.so',
}


GRALLOC = 'vendor/lib/hw/gralloc.lq.so'


def align_gralloc(data):
    # FD330 requires gmem_align_w (32 pixels). The ARMv7 allocator uses
    # this rounded width for both allocation size and returned pixel stride.
    # Replace adds r1, #1 and bic r8, r1, #1. Leave height alignment alone.
    original = bytes.fromhex('01 31 0c 9b 21 f0 01 08 51 1c 21 f0 01 01')
    aligned = bytes.fromhex('1f 31 0c 9b 21 f0 1f 08 51 1c 21 f0 01 01')
    if data.find(original) != 0x1054 or data.count(original) != 1:
        raise ValueError('unexpected gralloc stride calculation')
    return data.replace(original, aligned)


def sidecars(stage):
    # Redirect just the allocator import in the trial copy. The module's only
    # libcutils import must be ashmem_create_region. Keep ELF offsets fixed.
    gralloc = (stage / 'orig.so').read_bytes()
    if len(gralloc) != 13064 or b'gralloc-buffer\0' not in gralloc:
        raise ValueError('unexpected LIQUID gralloc')
    for old, new in [(b'libcutils.so\0', b'liblqdma.so\0'),
                     (b'ashmem_create_region\0', b'lq_dma_create_region\0')]:
        if gralloc.count(old) != 1 or len(new) > len(old):
            raise ValueError('unexpected allocator dependency')
        gralloc = gralloc.replace(old, new.ljust(len(old), b'\0'))
    libs = {name: (stage / name).read_bytes() for name in
            ('libglapi.so', 'libgallium_dri.so', 'liblqdma.so')}
    libs['hw/gralloc.lq.so'] = align_gralloc(gralloc)
    for name in ('libEGL', 'libGLESv1_CM', 'libGLESv2'):
        libs[f'egl/{name}_lq.so'] = (stage / f'{name}.so').read_bytes()
    if not all(data[:5] == b'\x7fELF\x01' and data[18:20] == b'\x28\x00'
               for data in libs.values()):
        raise ValueError('expected ARM32 shared objects')
    rc = 'on post-fs && property:ro.boot.lqgpu=1\n'
    for name in libs:
        rc += f'    restorecon /vendor/lib/{name}\n'
    for name, target in BINDINGS.items():
        rc += f'    mount none /vendor/lib/{name} /vendor/lib/{target} bind\n'
    files = {'vendor/lib/' + name: data for name, data in libs.items()}
    files['vendor/etc/init/liquid-mesa.rc'] = rc.encode()
    return files


def build_system(source, stage, dest):
    """Add the same optional driver to a clean A12 system image."""
    files = sidecars(stage)
    if dest.exists():
        raise FileExistsError(dest)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        image = Path(tmp) / 'system.img'
        root = Path(tmp) / 'system'
        root.mkdir()
        subprocess.run(['cp', '--sparse=always', source, image], check=True)
        subprocess.run(['mount', '-o', 'loop,rw,nosuid,nodev,noexec', image, root], check=True)
        try:
            lib = root / 'vendor/lib'
            if (lib / 'hw/gralloc.default.so').read_bytes() != (stage / 'orig.so').read_bytes():
                raise ValueError('unexpected base gralloc')
            for name, data in files.items():
                path = root / name
                if not path.parent.resolve(strict=True).is_relative_to(root):
                    raise ValueError('path outside vendor tree')
                reference = (root / 'vendor/etc/init/liquid-msm8974.rc' if name.endswith('.rc')
                             else lib / 'hw/gralloc.default.so')
                label = os.getxattr(reference, 'security.selinux')
                with path.open('xb') as stream:
                    stream.write(data)
                path.chmod(0o644)
                os.setxattr(path, 'security.selinux', label)
                if path.read_bytes() != data or os.getxattr(path, 'security.selinux') != label:
                    raise ValueError(f'invalid image entry {name}')
        finally:
            subprocess.run(['umount', root], check=True)
        subprocess.run(['e2fsck', '-fn', image], check=True)
        os.link(image, dest)


def pack(template, stage, dest, gralloc_update=None):
    files = sidecars(stage)
    header, parts = parse_image(template)
    entries = read_cpio(gzip.decompress(parts[1]))
    previous = {e[10]: e[11] for e in entries}
    reserved = {'lq_mesa', 'lq_gralloc_prev', 'lq_patch.list', 'sbin/lqblk', 'TRAILER!!!'}
    entries = [e for e in entries if not e[10].startswith('lqstg_') and e[10] not in reserved]
    if not any(b'service lqdump /sbin/lqblk dump-logs' in e[11]
               for e in entries if e[10].endswith('.rc')):
        raise ValueError('not a LIQUID rescue')
    if gralloc_update:
        # Use the installed trial's rescue as the reference in both directions.
        manifest = f'{GRALLOC} /lqstg_3\n'
        old = previous.get('lqstg_3', b'')
        new = files[GRALLOC]
        if (previous.get('lq_mesa') != b'1' or
                manifest.encode() not in previous['lq_patch.list'].splitlines(keepends=True) or
                align_gralloc(old) != new or b'/lq_gralloc_prev' not in (stage / 'lqblk').read_bytes()):
            raise ValueError('expected matching original Mesa trial and update helper')
        if gralloc_update == 'rollback':
            old, new = new, old
        payload = {'lqstg_3': new, 'lq_gralloc_prev': old}
    else:
        manifest = ''.join(f'{name} /lqstg_{i}\n' for i, name in enumerate(files))
        payload = {f'lqstg_{i}': data for i, data in enumerate(files.values())}
    payload.update({'lq_mesa': b'1', 'lq_patch.list': manifest.encode(),
                    'sbin/lqblk': (stage / 'lqblk').read_bytes()})
    for name, data in payload.items():
        mode = 0o100755 if name == 'sbin/lqblk' else 0o100600
        entries.append((0, mode, 0, 0, 1, 0, 0, 0, 0, 0, name, data))
    if dest.exists():
        raise FileExistsError(dest)
    with TemporaryDirectory() as tmp:
        kernel, ramdisk, dt = [Path(tmp) / n for n in ('kernel', 'ramdisk', 'dt')]
        kernel.write_bytes(parts[0])
        dt.write_bytes(parts[3])
        ramdisk.write_bytes(gzip.compress(write_cpio(entries), mtime=0))
        pack_image(kernel_path=kernel, ramdisk_path=ramdisk, dt_path=dt,
                   output_path=dest, second_path=None, board_name=header['board_name'],
                   **{key: header[key] for key in ('cmdline', 'kernel_addr', 'ramdisk_addr',
                                                   'tags_addr', 'second_addr', 'page_size')})
    check, images = parse_image(dest)
    contents = {e[10]: e[11] for e in read_cpio(gzip.decompress(images[1]))}
    if (dest.stat().st_size >= 16 * 1024**2 or not check['id_matches_payload']
            or images[0] != parts[0] or images[3] != parts[3]
            or any(contents.get(k) != v for k, v in payload.items())):
        raise ValueError('rescue verification failed')
    print('verified', len(manifest.splitlines()), 'sidecars;', dest.stat().st_size, 'bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('template', 'stage', 'dest'):
        parser.add_argument(arg, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--system', action='store_true',
                      help='use a raw A12 system template to build a full ext4 image')
    mode.add_argument('--gralloc-update', choices=('apply', 'rollback'),
                        help='only update gralloc, using the initial Mesa rescue as template')
    args = parser.parse_args()
    if args.system:
        build_system(args.template, args.stage, args.dest)
    else:
        pack(args.template, args.stage, args.dest, args.gralloc_update)
