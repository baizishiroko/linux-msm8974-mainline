from pathlib import Path
import struct
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
from capstone.arm import ARM_OP_IMM, ARM_OP_MEM, ARM_REG_PC

data = Path("/tmp/rrescue/sbin/adbd").read_bytes()
text_off, text_addr, text_size = 0x100, 0x8100, 0x1eda8
code = data[text_off:text_off+text_size]
md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
md.detail = True; md.skipdata = True
insns = list(md.disasm(code, text_addr))
print("total insns", len(insns))

targets = {0x28698: "android_adb", 0x286ac: "ffs_ep0", 0x2b930: "using_ffs"}
hits = {k: [] for k in targets}
for i, ins in enumerate(insns):
    if ins.mnemonic == ".byte" or ins.mnemonic == ".short" or ins.mnemonic == ".word": continue
    for op in ins.operands:
        if op.type == ARM_OP_IMM:
            v = op.imm & 0xffffffff
            if v in targets:
                hits[v].append(i)
        elif op.type == ARM_OP_MEM and op.mem.base == ARM_REG_PC:
            addr = ((ins.address + 4) & ~3) + op.mem.disp
            foff = addr - 0x8000
            if 0 <= foff <= len(data) - 4:
                v = struct.unpack_from("<I", data, foff)[0]
                if v in targets:
                    hits[v].append(i)

for k, name in targets.items():
    print(f"=== {name} {hex(k)}: {len(hits[k])} hits")
    for i in hits[k][:3]:
        print("\n".join(f"  {x.address:08x}: {x.mnemonic} {x.op_str}" for x in insns[max(0,i-20):min(len(insns),i+45)]))
        print("---")
