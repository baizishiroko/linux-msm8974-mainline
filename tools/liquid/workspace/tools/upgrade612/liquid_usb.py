#!/usr/bin/env python3
"""Stage the LIQUID configfs fix and a matching single-file rollback."""
import argparse
from pathlib import Path

from display_trial import USB
from liquid_vintf import stage_patch


def configure_usb(text):
    marker = '\nsleep 4\nG=/config/usb_gadget/g1\n'
    if text.count(marker) != 1:
        raise ValueError('unexpected LIQUID gadget setup')
    prefix, original = text.split(marker)
    if ('androidboot.liquid_serial=1' not in prefix or 'LQ_LEGACY' not in prefix
            or 'ln -s ../../functions/ffs.adb ' not in original):
        raise ValueError('expected the original A12-33 USB script')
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
