import struct
d = open("/mnt/g/msm8974/audit/liquid-live-inventory-now/imem_ro.bin", "rb").read()
print("len", len(d))
for off in list(range(0, 0x700, 16)) + list(range(0xfc0, 0x1000, 16)):
    vals = struct.unpack_from("<4I", d, off)
    if any(vals) or off >= 0xfc0:
        print(f"{off:04x}: " + " ".join(f"{v:08x}" for v in vals))
