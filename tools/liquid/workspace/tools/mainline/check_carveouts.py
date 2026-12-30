"""Check LIQUID's stock firmware carveout in a compiled DTB, offline."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess as sp
import sys

# Stock QCDT memblock-remove: start 0x05d00000, length 0x0a200000.
START, END = 0x05D00000, 0x0FF00000


def coverage(regions):
    cursor = START
    for start, end in sorted(regions):
        if end <= cursor or start >= END:
            continue
        if start > cursor:
            raise ValueError(f'unreserved firmware memory: {cursor:#x}..{min(start, END):#x}')
        cursor = max(cursor, end)
    if cursor < END:
        raise ValueError(f'unreserved firmware memory: {cursor:#x}..{END:#x}')


def inspect(path):
    data = path.read_bytes()
    if len(data) < 40 or struct.unpack_from('>II', data) != (0xD00DFEED, len(data)):
        raise ValueError('not an exact flattened device tree')

    def get(node, prop, kind='x'):
        return sp.check_output(['fdtget', '-t', kind, str(path), node, prop],
                               text=True, stderr=sp.PIPE, timeout=10).strip()

    parent = '/reserved-memory'
    if get(parent, '#address-cells') != '1' or get(parent, '#size-cells') != '1':
        raise ValueError('unexpected reserved-memory cell geometry')
    if get(parent, 'ranges'):
        raise ValueError('translated reserved-memory is unsupported')
    children = sp.check_output(['fdtget', '-l', str(path), parent], text=True, timeout=10).splitlines()
    regions, evidence = [], []
    for name in children:
        node = parent + '/' + name
        props = sp.check_output(['fdtget', '-p', str(path), node], text=True, timeout=10).splitlines()
        if 'status' in props and get(node, 'status', 's') not in ('ok', 'okay'):
            continue
        cells = [int(x, 16) for x in get(node, 'reg').split()]
        if not cells or len(cells) % 2:
            raise ValueError('invalid reservation: ' + node)
        for start, size in zip(cells[::2], cells[1::2]):
            end = start + size
            if not size or end > 2**32:
                raise ValueError('invalid reservation size: ' + node)
            if start < END and end > START:
                if 'no-map' not in props or 'reusable' in props:
                    raise ValueError('firmware region must be no-map and non-reusable: ' + node)
                regions.append((start, end))
                evidence.append({'node': node, 'start': start, 'end': end})
    coverage(regions)
    return {'scope': 'static stock firmware carveout coverage only; no hardware acceptance',
            'dtb_sha256': hashlib.sha256(data).hexdigest(), 'required_start': START,
            'required_end': END, 'regions': evidence, 'coverage_passed': True,
            'deployment_approved': False}


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('usage: check_carveouts.py compiled.dtb')
    print(json.dumps(inspect(Path(sys.argv[1])), indent=2))
