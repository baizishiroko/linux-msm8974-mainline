"""Offline-only RAM Console candidate audit.

This does not modify kernel source, boot images, or devices. It pins the available
3.4.113 source, derives the smallest candidate patch concept, and checks that the
candidate preserves the existing Android RAM Console code path.
"""
from pathlib import Path
import hashlib
import json
import re
import subprocess
from datetime import datetime

ROOT = Path(__file__).resolve().parents[2]
SRC = Path('/root/msm8974-hh11/msm8974/work/kernel-8974')
OUT = ROOT / 'audit/liquid-stock-console-02'
PINS = {
    'arch/arm/mach-msm/board-8974.c': '33215541f1cddcb42511001900879fe901343f8534f057d405daff219bb852a3',
    'drivers/staging/android/persistent_ram.c': 'a557712bfbbcc99baa238ac4b12f1c3fd3a5623edf33377be70ecc21d14b46e4',
    'drivers/staging/android/ram_console.c': '8996ccf0ab73857340e10d07c9fff0cd0dab5381915937dfd6318646d3b7f220',
}


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def main():
    require(SRC.is_dir(), 'available source tree missing')
    require(not OUT.exists() and OUT.resolve() == OUT, 'audit output already exists')
    source_hashes = {}
    for rel, expected in PINS.items():
        path = SRC / rel
        require(path.is_file() and sha(path) == expected, 'source drift: ' + rel)
        source_hashes[rel] = expected

    board = (SRC / 'arch/arm/mach-msm/board-8974.c').read_text(errors='replace')
    persistent = (SRC / 'drivers/staging/android/persistent_ram.c').read_text(errors='replace')
    ram = (SRC / 'drivers/staging/android/ram_console.c').read_text(errors='replace')
    def has(text, pattern):
        return re.search(pattern, text, re.M) is not None

    require(has(board, r'#define PERSISTENT_RAM_BASE 0x7FA00000'), 'board reservation base missing')
    require(has(board, r'#define RAM_CONSOLE_SIZE \(124\*SZ_1K \* 2\)'), 'board reservation size missing')
    require('persistent_ram_early_init(&per_ram);' in board, 'early reservation call missing')
    require('platform_device_register(&ram_console_device);' in board, 'platform registration missing')
    require('memblock_reserve(ram->start, ram->size);' in persistent, 'memblock reservation missing')
    require('persistent_ram_init_ringbuffer(&pdev->dev, true);' in ram, 'probe ringbuffer call missing')
    require('register_console(&ram_console);' in ram, 'console registration missing')
    require('if (!prz)' in ram and 'if (persistent_ram_old_size(prz) == 0)' in ram,
            'last_kmsg guards missing')

    # A candidate patch is a textual specification only. It is deliberately not
    # applied because the exact stock 3.4.0 source is unavailable.
    patch = (
        '# Offline candidate only; do not apply to a different kernel generation.\n\n'
        '1. Require the exact stock 3.4.0 source matching 3.4.0-g129ca14-dirty.\n'
        '2. Preserve board-8974 legacy platform registration and PERSISTENT_RAM_BASE 0x7FA00000.\n'
        '3. Add a build-time assertion that CONFIG_ANDROID_PERSISTENT_RAM and CONFIG_ANDROID_RAM_CONSOLE are both enabled.\n'
        '4. Add an init-time diagnostic for reservation failure and platform registration failure.\n'
        '5. Keep /proc/last_kmsg creation conditional on a nonzero old persistent buffer.\n'
        '6. Validate the resulting boot image and DT selection offline before any device test.\n'
    )

    evidence = {
        'scope': 'Offline candidate audit only; no source, image, or device mutation.',
        'time': datetime.now().astimezone().isoformat(),
        'source_release': '3.4.113 available source; not stock 3.4.0 proof',
        'source_hashes': source_hashes,
        'implementation_checks': {
            'persistent_ram_base': '0x7FA00000',
            'ram_console_size_bytes': 124 * 1024 * 2,
            'early_reservation_call': True,
            'platform_registration_call': True,
            'memblock_reserve': True,
            'probe_ringbuffer': True,
            'register_console': True,
            'last_kmsg_old_buffer_guard': True,
        },
        'candidate_patch_spec': patch,
        'live_device_evidence': {
            'persistent_console': False,
            'ram_console_driver_controls_only': True,
            'matching_platform_devices': 0,
            'device_write': False,
            'boot_attempted': False,
        },
        'deployment_approved': False,
    }
    OUT.mkdir()
    (OUT / 'candidate.json').write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    (OUT / 'candidate.patch-spec.txt').write_text(patch, encoding='utf-8')
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    main()
