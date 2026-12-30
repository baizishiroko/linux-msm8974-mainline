import gzip, sys
from pathlib import Path
sys.path.insert(0, "/mnt/g/msm8974/tools")
from pack_boot import parse_image

data = Path("/tmp/rrescue/sbin/adbd").read_bytes()
# Thumb-2 movw/movt scan to find literal refs to 0x28698 and 0x286ac
def decode_movw(hw1, hw2):
    i = (hw1 >> 10) & 1
    imm4 = hw1 & 0xf
    imm3 = (hw2 >> 12) & 7
    imm8 = hw2 & 0xff
    return (imm4 << 12) | (i << 11) | (imm3 << 8) | imm8

refs = {0x28698: [], 0x286ac: [], 0x2b930: []}
for off in range(0x100, 0x1eea8 - 4, 2):
    hw1 = int.from_bytes(data[off:off+2], "little")
    hw2 = int.from_bytes(data[off+2:off+4], "little")
    if (hw1 & 0xfbf0) == 0xf240:  # movw
        imm = decode_movw(hw1, hw2)
        rd = (hw2 >> 8) & 0xf
        for j in range(2, 24, 2):
            h1 = int.from_bytes(data[off+j:off+j+2], "little")
            h2 = int.from_bytes(data[off+j+2:off+j+4], "little")
            if (h1 & 0xfbf0) == 0xf2c0:
                imm16 = decode_movw(h1, h2)
                rd2 = (h2 >> 8) & 0xf
                if rd2 == rd and (imm | (imm16 << 16)) in refs:
                    refs[imm | (imm16 << 16)].append(off + 0x8000)
for k, v in refs.items():
    print("MOVW refs to", hex(k), [hex(x) for x in v])

h, p = parse_image(Path("/mnt/g/msm8974/out/backup/stock_boot.img"))
kern = p[0]
for magic in [b"IKCFG_ST", b"\x1f\x8b\x08"]:
    idx = kern.find(magic)
    print("magic", magic, idx)
idx = kern.find(b"IKCFG_ST")
if idx >= 0:
    cfg = gzip.decompress(kern[idx+8:]).decode("utf-8", "replace")
    for ln in cfg.splitlines():
        if any(k in ln.upper() for k in ["USB_ANDROID", "USB_F_", "USB_G_", "USB_GADGET", "USB_MSM", "USB_DWC", "USB_CONFIGFS", "USB_CHIPIDEA", "USB_PHY"]):
            print(ln)