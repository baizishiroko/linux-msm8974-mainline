from pathlib import Path
import struct
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

data = Path("/tmp/rrescue/sbin/adbd").read_bytes()
for name, val in [("android_adb", 0x28698), ("ffs_ep0", 0x286ac), ("using_ffs", 0x2b930)]:
    pat = struct.pack("<I", val)
    pos = 0
    offs = []
    while True:
        p = data.find(pat, pos)
        if p < 0: break
        offs.append(p)
        pos = p + 1
    print(name, "pointer at offsets:", [hex(x) for x in offs])
    # search code for literal load pointing to these offsets
    for p in offs:
        va_target = p + 0x8000
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        md.skipdata = True
        insns = list(md.disasm(data[0x100:0x1eea8], 0x8100))
        for i, ins in enumerate(insns):
            if ins.mnemonic == "ldr" and "#0x" in ins.op_str and "pc," in ins.op_str:
                try:
                    hexpart = ins.op_str.split("@")[-1].strip()
                    target_va = int(hexpart, 16)
                    if target_va == va_target:
                        print("  LDR hit at", hex(ins.address))
                        print("\n".join(f"    {x.address:08x}: {x.mnemonic} {x.op_str}" for x in insns[max(0,i-15):min(len(insns),i+40)]))
                except Exception:
                    pass