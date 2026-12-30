import re
import struct

b = open('/mnt/g/msm8974/out/liquid-audit-20261228-0042/stock-readback/p05-aboot.bin', 'rb').read()
for val in (0x77665500, 0x12345678, 0x77665502, 0x776655ee):
    needle = struct.pack('<I', val)
    print(hex(val), 'count=', b.count(needle), [hex(m.start()) for m in list(re.finditer(re.escape(needle), b))[:8]])

strings = re.findall(rb'[ -~]{5,}', b)
for s in strings:
    low = s.lower()
    if any(k in low for k in (b'bootloader', b'fastboot', b'reboot', b'flash:', b'partition', b'erase:', b'download')):
        if len(s) < 140:
            print(s.decode())
