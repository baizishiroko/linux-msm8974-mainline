from pathlib import Path
import struct, subprocess

data = Path("/tmp/rrescue/sbin/adbd").read_bytes()
def get32(off): return struct.unpack_from("<I", data, off)[0]

targets = {0x28698: [], 0x286ac: [], 0x2b930: [], 0x286c8: [], 0x286d4: []}
for off in range(0x100, 0x1eea8 - 4, 4):
    ins = get32(off)
    # ARM MOVW: cond 0011 0000 imm4 Rd imm8 -> e3000000 mask fbf00000
    if (ins & 0xFBF00000) == 0xE3000000:
        imm4 = (ins >> 16) & 0xF
        rd = (ins >> 12) & 0xF
        imm8 = ins & 0xFF
        imm = (imm4 << 12) | imm8
        for j in range(4, 28, 4):
            i2 = get32(off + j)
            if (i2 & 0xFBF00000) == 0xE3400000 and ((i2 >> 12) & 0xF) == rd:
                imm16 = ((i2 >> 16) & 0xF) << 12 | (i2 & 0xFF)
                val = imm | (imm16 << 16)
                if val in targets:
                    targets[val].append(off + 0x8000)
    # LDR Rt, [PC, #imm]: e59f
    if (ins & 0xFFFF0000) == 0xE59F0000 or (ins & 0x0F7F0000) == 0x051F0000:
        imm12 = ins & 0xFFF
        pc = off + 0x8000 + 8
        addr = pc + imm12 if (ins & 0x00800000) else pc - imm12
        foff = addr - 0x8000
        if 0 <= foff <= len(data) - 4:
            val = get32(foff)
            if val in targets:
                targets[val].append(off + 0x8000)

for k, v in targets.items():
    print("refs", hex(k), [hex(x) for x in v])
    for addr in v[:3]:
        s = addr - 64
        e = addr + 160
        out = subprocess.check_output(["llvm-objdump", "-d", "--start-address="+hex(s), "--stop-address="+hex(e), "/tmp/rrescue/sbin/adbd"], text=True)
        print(out)