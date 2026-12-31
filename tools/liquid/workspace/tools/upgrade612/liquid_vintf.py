#!/usr/bin/env python3
"""Stage the LIQUID ARM32 kernel contract on top of the A12-22 image."""
import argparse
from pathlib import Path
import subprocess
import tempfile
from xml.etree import ElementTree as ET

from display_trial import build_patch_rescue

MANIFEST = 'vendor/etc/vintf/manifest.xml'
MATRIX = 'system/etc/vintf/compatibility_matrix.6.xml'
# Board-specific requirements, in addition to the Android 12 ARM and ext4
# conditions. Keep the existing kernel branches and HAL requirements intact.
REQUIRED = '''ARM AEABI CPU_SW_DOMAIN_PAN MSM8974_LIQUID_BRINGUP
IKCONFIG IKCONFIG_PROC ANDROID_BINDER_IPC ANDROID_BINDERFS ASHMEM
SECURITY_SELINUX SECCOMP SECCOMP_FILTER NAMESPACES CGROUPS TMPFS_XATTR
EXT4_FS EXT4_FS_POSIX_ACL EXT4_FS_SECURITY TMPFS_POSIX_ACL DEVTMPFS
UNIX INOTIFY_USER EPOLL EVENTFD FUTEX SHMEM SYSFS PROC_FS
DRM_MSM I2C_QUP BATTERY_SBS TOUCHSCREEN_ATMEL_MXT'''.split()


def add_kernel(text):
    matrix = ET.fromstring(text)
    if (matrix.tag != 'compatibility-matrix' or matrix.get('level') != '6'
            or matrix.get('type') != 'framework'
            or not matrix.findall("kernel[@version='5.10.43']")
            or any(k.get('version', '').startswith('6.12.') for k in matrix.findall('kernel'))):
        raise ValueError('expected unmodified Android 12 level 6 framework matrix')
    kernel = ET.Element('kernel', version='6.12.0', level='6')
    for name in sorted(REQUIRED + ['DEVKMEM', 'OABI_COMPAT']):
        config = ET.SubElement(kernel, 'config')
        ET.SubElement(config, 'key').text = 'CONFIG_' + name
        ET.SubElement(config, 'value', type='tristate').text = 'y' if name in REQUIRED else 'n'
    ET.indent(kernel, space='    ', level=1)
    block = ET.tostring(kernel, encoding='unicode')
    end = '</compatibility-matrix>'
    result = text.replace(end, f'    {block}\n{end}')
    if len(ET.fromstring(result)) != len(matrix) + 1:
        raise ValueError('failed to extend framework matrix')
    return result


def set_kernel_level(text):
    manifest = ET.fromstring(text)
    if (manifest.tag != 'manifest' or manifest.get('type') != 'device'
            or manifest.get('target-level') != 'legacy' or manifest.find('kernel') is not None):
        raise ValueError('expected LIQUID legacy manifest without a kernel level')
    updated = text.replace('</manifest>', '    <kernel target-level="6"/>\n</manifest>')
    if len(ET.fromstring(updated)) != len(manifest) + 1:
        raise ValueError('failed to set the kernel level')
    return updated


def prepare(source, output, helper):
    stage_patch(source, output, helper, ((MATRIX, add_kernel), (MANIFEST, set_kernel_level)))


def stage_patch(source, output, helper, transforms, *, template=None):
    """Preserve original inodes and prepare matching forward and rollback stages."""
    output.mkdir(parents=True, exist_ok=False)
    image = output / 'system-a12-liquid.raw.img'
    subprocess.run(['cp', '--sparse=always', source / image.name, image], check=True)
    with tempfile.TemporaryDirectory() as mount:
        root = Path(mount)
        subprocess.run(['mount', '-o', 'loop,rw,nosuid,nodev,noexec', image, root], check=True)
        try:
            files = {}
            for name, transform in transforms:
                path = (root / name).resolve(strict=True)
                if not path.is_relative_to(root) or not path.is_file():
                    raise ValueError('unexpected VINTF path')
                original = path.read_text()
                updated = transform(original)
                files[name] = (updated, original)
                path.write_text(updated)
        finally:
            subprocess.run(['umount', root], check=True)
    subprocess.run(['e2fsck', '-fn', image], check=True)
    for index, dest in enumerate((output, output / 'rollback')):
        dest.mkdir(exist_ok=True)
        stages = []
        for i, (name, versions) in enumerate(files.items()):
            (dest / f'stage_{i}.bin').write_text(versions[index])
            stages.append(f'{name} /lqstg_{i}\n')
        (dest / 'lq_patch.list').write_text(''.join(stages))
        build_patch_rescue(template or source / 'boot-rescue-display.img', dest, helper=helper)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('helper', type=Path, help='statically linked ARM32 lqblk')
    args = parser.parse_args()
    prepare(args.source, args.output, args.helper)
