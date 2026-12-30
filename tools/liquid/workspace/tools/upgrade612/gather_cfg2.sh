#!/usr/bin/env bash
S=/root/liquid-mainline/linux
K=/root/msm8974-hh11/msm8974/work/kernel-8974
echo "=== usb in 6.12 qcom-msm8974.dtsi ==="
grep -n -i -B 2 -A 18 "usb@\|dwc3\|chipidea" "$S/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi"
echo "=== sdhc_1 in other 6.12 boards ==="
grep -rn -A 20 "&sdhc_1 {" "$S/arch/arm/boot/dts/qcom/" | head -80
echo "=== pm8941 dtsi top ==="
head -95 "$S/arch/arm/boot/dts/qcom/pm8941.dtsi"
echo "=== 3.4 sdcc1 supplies phandles 0x41 and 0x2c ==="
python3 - <<'PY'
import re
s = open('/mnt/g/msm8974/device/qcom/msm8974-liquid/dts/decompiled-liquid-v2.dts').read()
for ph in ('0x41', '0x2c'):
    for m in re.finditer(r'phandle = <' + ph + r'>', s):
        start = s.rfind('\n\t\t', 0, m.start())
        print(s[max(0, m.start()-500):m.end()+50])
PY
echo "=== 3.4 qcom,spmi power-on ==="
grep -n -B 15 -A 10 "power-on@" /mnt/g/msm8974/device/qcom/msm8974-liquid/dts/decompiled-liquid-v2.dts | head -60
