#!/usr/bin/env python3
"""Prepare a one-boot bridge for the stock LIQUID -> Android 12 databases."""
import argparse
from pathlib import Path
import re

from display_trial import RC, USB
from liquid_vintf import stage_patch


def configure_rc(text, clock_uid):
    start = '    start liquid_logcat\n'
    if text.count(start) != 1 or 'liquid_legacy_' in text:
        raise ValueError('expected unmodified LIQUID post-fs-data action')
    before, after = text.split(start)
    if 'on post-fs-data' not in before or not 10000 <= clock_uid <= 19999:
        raise ValueError('missing data mount or unexpected DeskClock UID')
    services = ''
    for name, uid in [('gate', 'root'), ('phone', 'radio'), ('clock', clock_uid)]:
        before += f'    exec_start liquid_legacy_{name}\n'
        services += f'''
service liquid_legacy_{name} /system/bin/timeout 15 /system/bin/sh /vendor/bin/liquid-usb-setup.sh {name}
    user {uid}
    group {uid}
    seclabel u:r:init:s0
    disabled
    oneshot
    stdio_to_kmsg
'''
    return before + start + after + services


def configure_script(text, tag):
    prefix = '#!/system/bin/sh\n'
    if (not text.startswith(prefix) or 'LQ_SERIAL_WINDOW' not in text
            or 'LQ_LEGACY' in text or not re.fullmatch('native-r[0-9]+', tag)):
        raise ValueError('unexpected LIQUID serial script or trial tag')
    bridge = Path(__file__).with_name('liquid_legacy.sh').read_text()
    return prefix + f'''if [ "$#" -gt 0 ]; then
    if [ "$1" = gate ]; then
        [ "$(id -u)" = 0 ] || exit 1
        case " $(cat /proc/cmdline) " in *' liquid.build={tag} '*) ;; *) exit 0 ;; esac
        case " $(cat /proc/cmdline) " in *' androidboot.liquid_serial=1 '*) ;; *) exit 0 ;; esac
        grep -q 'qcom,msm8974-liquid' /proc/device-tree/compatible || exit 0
        # Only init reads the boot arguments. The app services get no extra groups.
        umask 022
        touch /dev/liquid_legacy_trial || exit 1
        echo LQ_LEGACY gate_ready
        exit 0
    fi
    [ -f /dev/liquid_legacy_trial ] || exit 0
{bridge.removeprefix(prefix)}
    exit 0
fi
''' + text.removeprefix(prefix)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('helper', type=Path)
    parser.add_argument('template', type=Path, help='rescue image with two stage slots')
    parser.add_argument('--tag', required=True, help='one authorized temporary boot tag')
    parser.add_argument('--clock-uid', required=True, type=int, help='DeskClock UID from dumpsys package')
    args = parser.parse_args()
    stage_patch(args.source, args.output, args.helper, (
        (RC, lambda text: configure_rc(text, args.clock_uid)),
        (USB, lambda text: configure_script(text, args.tag)),
    ), template=args.template)
