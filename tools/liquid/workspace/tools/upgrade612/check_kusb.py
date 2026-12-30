import sys
from pathlib import Path
sys.path.insert(0, "/mnt/g/msm8974/tools")
from pack_boot import parse_image
h, p = parse_image(Path("/mnt/g/msm8974/out/backup/stock_boot.img"))
k = p[0]
print("cmdline header:", h["cmdline"])
for s in [b"android_usb", b"f_ffs", b"f_adb", b"usb-ffs", b"android0", b"androidusb", b"g_android"]:
    print(s, k.find(s))