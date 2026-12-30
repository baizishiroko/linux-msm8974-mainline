#!/bin/bash
llvm-objdump -d /tmp/rrescue/sbin/adbd > /tmp/adbd.dis
python3 - <<'PY'
import gzip
from pathlib import Path
import sys
sys.path.insert(0, "/mnt/g/msm8974/tools")
from pack_boot import parse_image

text = Path("/tmp/adbd.dis").read_text()
lines = text.splitlines()
for target in ["28698", "286ac", "2b930", "286c4", "286d0", "286e0", "286f8"]:
    print("=== refs to", target)
    shown = 0
    for i, ln in enumerate(lines):
        if target in ln.lower():
            print("\n".join(lines[max(0, i-10):min(len(lines), i+14)]))
            print("---")
            shown += 1
            if shown >= 2:
                break

h, p = parse_image(Path("/mnt/g/msm8974/out/backup/stock_boot.img"))
kern = p[0]
idx = kern.find(b"IKCFG_ST")
if idx >= 0:
    cfg = gzip.decompress(kern[idx+8:]).decode("utf-8", "replace")
    for ln in cfg.splitlines():
        if any(k in ln.upper() for k in ["USB_ANDROID", "USB_F_", "USB_G_", "USB_GADGET", "USB_MSM", "USB_DWC", "USB_CONFIGFS", "USB_CHIPIDEA", "USB_PHY"]):
            print(ln)
else:
    print("NO IKCFG")
PY
