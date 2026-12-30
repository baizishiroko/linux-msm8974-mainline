#!/usr/bin/env python3
"""Prepare an unpublished Android 12 copy. Never reopen an existing image for writes."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from repair_liquid_offline import ROOT, SIZE, digest, fsck, mounted, require

STORE = Path('/root/a12')
BASE = STORE / 'system-squeak-arm32_binder64-ab-vndklite-vanilla.img'
ARCHIVE = BASE.with_suffix('.img.xz')
ARCHIVE_SHA = 'cccb8e162a7000bd4f355e9b82daede35306b52498a86219b0894a195c2cf51a'
BASE_SHA = 'c1d18c8aedef7cfb0949ebc376065d618b322c7b5a43f1d429f345a2b5f69889'
DEST = STORE / 'liquid-a12-02'
AUDIT = ROOT / 'audit/liquid-a12'


def isolated():
    require(os.geteuid() == 0, 'run under WSL root')
    require(os.readlink('/proc/self/ns/mnt') != os.readlink('/proc/1/ns/mnt'), 'private mount namespace required')
    require(sp.check_output(['findmnt', '-n', '-o', 'PROPAGATION', '-T', '/'], text=True).strip() == 'private', 'private propagation required')


@contextmanager
def fresh_copy():
    isolated()
    for p, sha in [(ARCHIVE, ARCHIVE_SHA), (BASE, BASE_SHA)]:
        require(p.is_file() and p.resolve() == p and digest(p) == sha, 'changed input: ' + str(p))
    require(shutil.disk_usage(STORE).free > SIZE + 128 * 1024**2, 'insufficient workspace')
    with tempfile.TemporaryDirectory(prefix='build-a12-', dir=STORE) as temp:
        work = Path(temp)
        image = work / 'candidate.img'
        mnt = work / 'fs'
        mnt.mkdir()
        shutil.copyfile(BASE, image)
        require(digest(image) == BASE_SHA, 'base copy mismatch')
        fsck(image)
        sp.run(['resize2fs', image, '3G'], check=True)
        require(image.stat().st_size == SIZE, 'expanded length')
        fsck(image)
        yield image, mnt


if __name__ == '__main__':
    with fresh_copy() as (image, mnt):
        with mounted(image, mnt, True):
            for line in (mnt / 'system/build.prop').read_text().splitlines():
                if line.startswith(('ro.build.version.', 'ro.system.product.cpu.abi')):
                    print(line)
        print('Validated disposable copy (unmounted):', digest(image))
