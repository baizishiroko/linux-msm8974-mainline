import struct
from pathlib import Path

out = Path("/mnt/g/msm8974/out/upgrade-612-physical-03")

def parse_ring(p, label):
    data = p.read_bytes()
    print(f"=== {label}: size={len(data)} magic={data[:16]!r}")
    pos, wrap = struct.unpack_from("<II", data, 8)
    print(f"pos={pos} wrap={wrap}")
    cap = len(data) - 4096
    body = data[4096:]
    if wrap or pos > cap:
        txt = body[pos:cap] + body[:min(pos, cap)]
    else:
        txt = body[:pos]
    t = txt.decode("utf-8", "replace").replace("\r", "")
    outp = out / (label + ".txt")
    outp.write_text(t, encoding="utf-8")
    print(f"saved {outp} chars={len(t)}")
    return t

t1 = parse_ring(out / "v4_lqr.bin", "v4_lqr_parsed")
t2 = parse_ring(out / "v4_lql.bin", "v4_lql_parsed")

p12 = (out / "v4_p12log.bin").read_bytes()
# scan p12 for printable kernel log lines
import re
s = p12.decode("utf-8", "replace")
runs = re.findall(r"[\x09\x0a\x0d\x20-\x7e]{80,}", s)
(out / "v4_p12log_strings.txt").write_text("\n".join(runs), encoding="utf-8")
print(f"p12 printable runs: {len(runs)}, total chars={sum(len(r) for r in runs)}")