#!/bin/bash
python3 - <<'PY'
from pathlib import Path
p = Path("/mnt/g/msm8974/tools/upgrade612/build_v3_run.sh")
s = p.read_text(encoding="utf-8")
s = s.replace("-liquid-v5", "-liquid-v5b").replace("boot-612-v5.img", "boot-612-v5b.img").replace("BUILD_V5_OK", "BUILD_V5B_OK")
p.write_text(s, encoding="utf-8")
p2 = Path("/mnt/g/msm8974/tools/upgrade612/test_v5_run.py")
t = p2.read_text(encoding="utf-8")
t = t.replace("boot-612-v5.img", "boot-612-v5b.img").replace('v5_run1', 'v5b_run1').replace('v5_usb_serial.log', 'v5b_usb_serial.log').replace('v5_boot_timeline.log', 'v5b_boot_timeline.log')
p2.write_text(t, encoding="utf-8")
print("renamed v5b")
PY