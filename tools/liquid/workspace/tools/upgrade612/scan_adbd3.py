from pathlib import Path
import struct, subprocess

data = Path("/tmp/rrescue/sbin/adbd").read_bytes()
def get32(off): return struct.unpack_from("<I", data, off)[0]
def ror(val, r):
    r &= 31
    return ((val >> r) | (val << (32 - r))) & 0xffffffff if r else val

targets = {0x28698: [], 0x286ac: [], 0x2b930: [], 0x286c8: [], 0x286d4: [], 0x286dc: []}
for off in range(0x100, 0x1eea8 - 4, 4):
    ins = get32(off)
    if (ins & 0x0FEF0000) in (0x028F0000, 0x024F0000):
        imm8 = ins & 0xff
        rot = ((ins >> 8) & 0xf) * 2
        imm = ror(imm8, rot)
        pc = off + 0x8000 + 8
        val = (pc + imm) & 0xffffffff if (ins & 0x00800000) else (pc - imm) & 0xffffffff
        if val in targets:
            targets[val].append(off + 0x8000)

for k, v in targets.items():
    print("refs", hex(k), [hex(x) for x in v])
    for addr in v[:3]:
        s = addr - 80
        e = addr + 180
        out = subprocess.check_output(["llvm-objdump", "-d", "--start-address="+hex(s), "--stop-address="+hex(e), "/tmp/rrescue/sbin/adbd"], text=True)
        print(out)