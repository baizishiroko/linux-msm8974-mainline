#!/usr/bin/env python3
"""Remove unserved radio interfaces from the LIQUID Android 12 trial."""
import argparse
from pathlib import Path
from xml.etree import ElementTree as ET

from display_trial import FEATURES
from liquid_vintf import MANIFEST, stage_patch

RILD = 'vendor/etc/init/rild.legacy.rc'


def disable_rild(text):
    service = 'service ril-daemon /vendor/bin/hw/rild\n'
    if text.count(service) != 1 or '    disabled' in text:
        raise ValueError('unexpected legacy radio service')
    return text.replace(service, service + '    disabled\n')


def remove_unserved_radio(text):
    root = ET.fromstring(text)
    for name in ['android.hardware.radio', 'android.hardware.radio.deprecated']:
        entries = [h for h in root.findall('hal') if h.findtext('name') == name]
        if len(entries) != 1 or set(n.text for n in entries[0].iter('instance')) != {'slot1'}:
            raise ValueError('unexpected radio manifest')
        root.remove(entries[0])
    return ET.tostring(root, encoding='unicode') + '\n'


def tablet_features(text):
    root = ET.fromstring(text)
    if root.tag != 'permissions' or not root.findall('unavailable-feature'):
        raise ValueError('expected LIQUID tablet permissions')
    names = ['telephony', 'telephony.cdma', 'telephony.gsm', 'telephony.ims']
    additions = ''.join(f'    <unavailable-feature name="android.hardware.{name}" />\n'
                        for name in names)
    updated = text.replace('</permissions>', additions + '</permissions>')
    if len(ET.fromstring(updated)) != len(root) + len(names):
        raise ValueError('unexpected hardware feature XML')
    return updated


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('source', 'output', 'helper', 'template'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    stage_patch(args.source, args.output, args.helper, (
        (MANIFEST, remove_unserved_radio),
        (FEATURES, tablet_features),
        (RILD, disable_rild),
    ), template=args.template)

