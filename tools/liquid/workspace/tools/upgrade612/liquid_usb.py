#!/usr/bin/env python3
"""Stage the LIQUID configfs fix and a matching single-file rollback."""
import argparse
from pathlib import Path

from display_trial import USB
from liquid_vintf import stage_patch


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
                  'Keep ADB on MI_00' in original))
    if ('androidboot.liquid_serial=1' not in prefix or 'LQ_LEGACY' not in prefix
            or not (legacy or composite)):
        raise ValueError('expected an A12-33 or A12-34 USB script')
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
