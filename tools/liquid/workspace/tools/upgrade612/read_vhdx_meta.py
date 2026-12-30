import struct
import uuid

p = r'D:\Ubuntu-F\ext4.vhdx'
with open(p, 'rb') as f:
    f.seek(192 * 1024)
    rt = f.read(65536)
    assert rt[:4] == b'regi'
    entry_count = struct.unpack_from('<I', rt, 12)[0]
    regions = []
    for i in range(entry_count):
        off = 32 + i * 32
        g = uuid.UUID(bytes_le=rt[off:off + 16])
        pos, length, req = struct.unpack_from('<QII', rt, off + 16)
        regions.append((str(g), pos, length))
        print(f'region {g}: pos={pos} len={length}')

    meta_pos = [r[1] for r in regions if r[0] == '8b7ca206-4790-4b9a-b8fe-575f050f886e'][0]
    f.seek(meta_pos)
    m = f.read(65536)
    item_count = struct.unpack_from('<H', m, 10)[0]
    block_size = None
    virtual_size = None
    flags = None
    for i in range(item_count):
        off = 32 + i * 32
        ig = str(uuid.UUID(bytes_le=m[off:off + 16]))
        io, ilen, iflags, ires = struct.unpack_from('<IIBH', m, off + 16)
        val = m[meta_pos + io - meta_pos:meta_pos + io - meta_pos + ilen]
        print('meta item', ig, 'off', io, 'len', ilen, 'val', val.hex())
        if ig == 'caa16737-fa36-4d43-b3b6-33f0aa44e76b':
            block_size, flags = struct.unpack('<II', m[io:io + 8])
        if ig == '2fa54224-cd7b-4b7f-83c2-0b7b8a5b7a63':
            pass
        # Virtual disk size GUID = 2fa54224-cd7b-4b7f-83c2-0b7b8a5b7a63? check standard: 2FA54224-CD7B-4B7F-83C2-0B7B8A5B7A63 not standard
    # Standard VHDX metadata GUIDs:
    # File Parameters: CAA16737-FA36-4D43-B3B6-33F0AA44E76B
    # Virtual Disk Size: 2FA54224-CD7B-4B7F-83C2-0B7B8A5B7A63 -> actually 2fa54224-cd7b-4b7f-83c2-0b7b8a5b7a63? No: 2fa54224-cd7b-4b7f-83c2-0b7b8a5b7a63
    for i in range(item_count):
        off = 32 + i * 32
        ig = str(uuid.UUID(bytes_le=m[off:off + 16]))
        io, ilen, iflags, ires = struct.unpack_from('<IIBH', m, off + 16)
        if ilen == 8:
            print('u64 item', ig, struct.unpack('<Q', m[io:io + 8])[0])

    bat_pos = [r[1] for r in regions if r[0] == '2dc27766-f623-4200-9d64-115e9bfd4a08'][0]
    bat_len = [r[2] for r in regions if r[0] == '2dc27766-f623-4200-9d64-115e9bfd4a08'][0]
    f.seek(bat_pos)
    bat = f.read(min(bat_len, 64 * 1024 * 1024))
    entries = len(bat) // 8
    states = {}
    for i in range(entries):
        raw = struct.unpack_from('<Q', bat, i * 8)[0]
        st = raw & 0x7
        states[st] = states.get(st, 0) + 1
    print('BAT entries:', entries, 'states:', states, 'block_size:', block_size, 'flags:', hex(flags or 0))
