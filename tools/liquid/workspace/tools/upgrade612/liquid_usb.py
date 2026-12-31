from pathlib import Path
import argparse

from liquid_legacy import USB, stage_patch


KEEPAWAKE_SERIAL = r'''    (
        i=0
        while [ "$(getprop sys.boot_completed)" != 1 ] && [ "$i" -lt 180 ]; do
            i=$((i + 1))
            sleep 1
        done
        settings put system screen_off_timeout 1800000 >/dev/null 2>&1
        settings put global stay_on_while_plugged_in 3 >/dev/null 2>&1
        svc power stayon true >/dev/null 2>&1
        locksettings set-disabled true >/dev/null 2>&1
        input keyevent KEYCODE_WAKEUP >/dev/null 2>&1
        echo LQ_SERIAL_KEEPAWAKE > /dev/kmsg
    ) &
'''


def configure_usb(text):
    marker = '\nsleep 4\n'
    if text.count(marker) != 1:
        raise ValueError('unexpected LIQUID gadget setup')
    prefix, original = text.split(marker)
    legacy = (original.startswith('G=/config/usb_gadget/g1\n') and
              'ln -s ../../functions/ffs.adb ' in original)
    composite = (original.startswith('# LIQUID owns g1.') and
                 ('bind_usb adb_acm || acm_only bind_adb' in original or
                  'bound=adb_acm udc=$UDC ready=' in original or
                  'bound=adb-only udc=$UDC ready=' in original))
    if ('androidboot.liquid_serial=1' not in prefix or 'LQ_LEGACY' not in prefix
            or not (legacy or composite)):
        raise ValueError('expected an A12-33 or A12-34 USB script')
    # Ensure serial trial branch also applies keep-awake settings before exiting.
    serial_marker = 'if grep -qw androidboot.liquid_serial=1 /proc/cmdline; then'
    idx = prefix.find(serial_marker)
    if idx >= 0 and 'LQ_SERIAL_KEEPAWAKE' not in prefix[idx:]:
        tail = prefix[idx:]
        end = tail.rfind('    exit 0')
        if end >= 0:
            prefix = prefix[:idx] + tail[:end] + KEEPAWAKE_SERIAL + tail[end:]
    setup = Path(__file__).with_name('liquid_usb.sh').read_text()
    return prefix + '\nsleep 4\n' + setup.removeprefix('#!/system/bin/sh\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('helper', type=Path, help='ARM32 lqblk')
    parser.add_argument('template', type=Path, help='ordinary watch-patch rescue')
    args = parser.parse_args()
    stage_patch(args.source, args.output, args.helper, ((USB, configure_usb),),
                template=args.template)
