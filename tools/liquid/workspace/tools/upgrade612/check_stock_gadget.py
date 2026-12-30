import sys, re
from pathlib import Path
sys.path.insert(0, "/mnt/g/msm8974/tools")
from pack_boot import parse_image
h, p = parse_image(Path("/mnt/g/msm8974/out/backup/stock_boot.img"))
# kernel is p[0] (zImage). Extract embedded piggy (gzip/lzma) or search raw
k = p[0]
# Find gzip header with high chance of kernel
best = b""
import zlib
for m in re.finditer(b"\x1f\x8b\x08\x00", k):
    off = m.start()
    try:
        d = zlib.decompressobj(31)
        out = d.decompress(k[off:off+16*1024*1024], 64*1024*1024)
        if len(out) > len(best):
            best = out
    except Exception:
        pass
print("decompressed vmlinux size:", len(best))
if not best:
    best = k
for pat in [b"f_serial", b"gser", b"ttyGS", b"ffs", b"f_adb", b"android_adb", b"usb_function", b"android0", b"functions"]:
    idxs = [m.start() for m in re.finditer(re.escape(pat), best)][:5]
    print(pat, len([m for m in re.finditer(re.escape(pat), best)]), idxs)
# print strings near 'serial' function table
for m in re.finditer(b"[ -~]{5,}", best):
    s = m.group()
    if any(x in s for x in [b"f_ffs", b"f_serial", b"gser", b"ttyGS", b"f_adb", b"usb-ffs", b"android_usb"]):
        print(hex(m.start()), s[:120])