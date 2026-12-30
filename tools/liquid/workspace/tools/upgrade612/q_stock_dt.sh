#!/bin/bash
DT=/mnt/g/msm8974/audit/liquid-live-inventory/runtime.dtb
dtc -I dtb -O dts $DT > /tmp/stock_runtime.dts 2>/dev/null
grep -n -A80 'ssusb@f9200000' /tmp/stock_runtime.dts | head -100
echo "=== gcc node ==="
grep -n -A12 'gcc@fc400000' /tmp/stock_runtime.dts | head -20
echo "=== usb bam ==="
grep -n -A35 'usb_bam' /tmp/stock_runtime.dts | head -50
echo "=== stock clock-8974 xo / cxo_dwc3 ==="
grep -n 'cxo_dwc3\|cxo_otg\|CXO.*USB\|USB.*CXO' /root/msm8974-src/kernel/arch/arm/mach-msm/clock-8974.c | head -30