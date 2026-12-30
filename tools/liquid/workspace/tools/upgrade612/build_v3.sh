#!/usr/bin/env bash
# Build Linux 6.12 (Rongronggg9 qcom-msm8974-6.12.y) v3 for LIQUID physical boot.
set -euo pipefail
export LC_ALL=C
if [[ ${1:-} != --private ]]; then
    exec unshare -m --propagation private bash "$0" --private
fi
project=/mnt/g/msm8974
src=/root/liquid-mainline/linux
build=/root/liquid-mainline/build-physical-03
result=$project/out/upgrade-612-physical-03
PIN=432e2be01cde748af2e0b1c2288964655cfae005
test "$(git -C "$src" rev-parse HEAD)" = "$PIN"
mkdir -p "$build" "$result"
exec 8>"$build/physical.lock"
flock -n 8

overlay=$(mktemp -d /root/liquid-mainline/overlay-v3.XXXXXXXX)
cleanup() {
    umount "$src/fs/pstore" 2>/dev/null || true
    case "$overlay" in /root/liquid-mainline/overlay-v3.*) rm -rf -- "$overlay";; esac
}
trap cleanup EXIT
cp -a "$src/fs/pstore" "$overlay/pstore"
cp "$project/tools/upgrade612/liquid_v3_rescue.c" "$overlay/pstore/"
cp "$project/tools/upgrade612/liquid_v3_usbphy.c" "$overlay/pstore/"
printf '\nobj-y += liquid_v3_rescue.o\nobj-y += liquid_v3_usbphy.o\n' >>"$overlay/pstore/Makefile"
mount --bind "$overlay/pstore" "$src/fs/pstore"

cp /root/liquid-mainline/build-liquid/.config "$build/.config"
CMDLINE_STR="console=ttyMSM0,115200 init=/init rootfstype=ext4 rw maxcpus=1 cpuidle.off=1 clk_ignore_unused regulator_ignore_unused reboot=w panic=10 loglevel=8 ignore_loglevel androidboot.hardware=qcom androidboot.selinux=permissive enforcing=0"

scripts_cfg="$src/scripts/config --file $build/.config"
$scripts_cfg \
    --set-str LOCALVERSION -liquid-v3 \
    --set-str CMDLINE "$CMDLINE_STR" --enable CMDLINE_FORCE \
    --enable ARM_APPENDED_DTB --enable ATAGS --enable ARM_ATAG_DTB_COMPAT \
    --disable ARM_ATAG_DTB_COMPAT_CMDLINE_FROM_BOOTLOADER \
    --disable ARM_ATAG_DTB_COMPAT_CMDLINE_EXTEND \
    --disable ARM_ATAG_DTB_COMPAT_CMDLINE_FORCE \
    --enable MMC --enable MMC_BLOCK --set-val MMC_BLOCK_MINORS 32 \
    --enable MMC_SDHCI --enable MMC_SDHCI_PLTFM --enable MMC_SDHCI_MSM \
    --disable MMC_SDHCI_PCI --disable MMC_DEBUG \
    --enable EXT4_FS --enable F2FS_FS --enable OVERLAY_FS --enable TMPFS \
    --enable DEVTMPFS --enable DEVTMPFS_MOUNT --enable FUSE_FS \
    --enable SECURITY_SELINUX --enable SECURITY_SELINUX_DEVELOP \
    --enable SECURITY_SELINUX_BOOTPARAM --disable SECURITY_SELINUX_DISABLE \
    --set-str LSM "selinux" \
    --enable ANDROID_BINDER_IPC --enable ANDROID_BINDERFS \
    --set-str ANDROID_BINDER_DEVICES "binder,hwbinder,vndbinder" \
    --enable USB --enable USB_GADGET --enable USB_DWC3 --enable USB_DWC3_QCOM \
    --enable USB_DWC3_GADGET --enable USB_DWC3_DUAL_ROLE --disable USB_DWC3_HOST \
    --enable USB_LIBCOMPOSITE --enable USB_CONFIGFS \
    --enable USB_CONFIGFS_SERIAL --enable USB_CONFIGFS_ACM --enable USB_CONFIGFS_F_FS \
    --enable USB_F_SERIAL --enable USB_F_ACM --enable USB_F_FS --enable USB_U_SERIAL \
    --enable USB_G_SERIAL --enable U_SERIAL_CONSOLE \
    --disable USB_CONFIGFS_MASS_STORAGE --disable USB_MASS_STORAGE --disable USB_STORAGE --disable USB_UAS \
    --disable USB_CHIPIDEA --disable USB_CHIPIDEA_UDC --disable USB_CHIPIDEA_HOST \
    --enable POWER_RESET_QCOM_PON --enable SYSCON_REBOOT_MODE --enable REBOOT_MODE \
    --enable QCOM_RPMPD --enable REGULATOR_QCOM_SPMI --enable REGULATOR_QCOM_RPM \
    --enable COMMON_CLK_QCOM --enable MSM_MMCC_8974 \
    --enable INTERCONNECT_QCOM --enable INTERCONNECT_QCOM_MSM8974 \
    --enable WATCHDOG --enable QCOM_WDT \
    --disable MSM_DLOAD_MODE --disable PSTORE_RAM --disable PSTORE_CONSOLE \
    --disable CPU_FREQ --disable CPU_IDLE \
    --disable MODULES --disable DRM --disable MDSS_MDP \
    --disable BLK_DEV_INITRD --enable BLK_DEV_INITRD

export KBUILD_BUILD_USER=liquid KBUILD_BUILD_HOST=offline KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP="$(git -C "$src" show -s --format=%cD HEAD)"
args=(-C "$src" O="$build" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-)
make "${args[@]}" olddefconfig >"$result/build.log" 2>&1

# Critical options required built-in for physical boot + A12 SAR root.
for kv in \
    "CONFIG_ARM_APPENDED_DTB=y" "CONFIG_ATAGS=y" "CONFIG_CMDLINE_FORCE=y" \
    "CONFIG_MMC=y" "CONFIG_MMC_SDHCI=y" "CONFIG_MMC_SDHCI_MSM=y" "CONFIG_MMC_BLOCK=y" \
    "CONFIG_EXT4_FS=y" "CONFIG_OVERLAY_FS=y" "CONFIG_F2FS_FS=y" \
    "CONFIG_SECURITY_SELINUX=y" "CONFIG_SECURITY_SELINUX_DEVELOP=y" \
    "CONFIG_SECURITY_SELINUX_BOOTPARAM=y" \
    "CONFIG_USB_DWC3_QCOM=y" "CONFIG_USB_GADGET=y" "CONFIG_USB_CONFIGFS_F_FS=y" \
    "CONFIG_USB_G_SERIAL=y" "CONFIG_ANDROID_BINDER_IPC=y"; do
    grep -qx "$kv" "$build/.config" || { echo "missing $kv" >&2; grep "${kv%%=*}" "$build/.config" >&2 || true; exit 1; }
done
grep -E '^CONFIG_(CPU_FREQ|CPU_IDLE|MSM_DLOAD_MODE|PSTORE_RAM)=' "$build/.config" && { echo "forbidden config enabled" >&2; exit 1; } || true
grep -q '^# CONFIG_MODULES is not set' "$build/.config" || { echo "MODULES not disabled" >&2; exit 1; }

# Append exact initrd placeholder in DTS; ramdisk itself is a minimal cpio with NO /init
# so kernel executes root=/dev/mmcblk0p12 (A12 system-as-root /init).
# We compute ramdisk size first (fixed minimal gzip cpio built deterministically).
python3 -B - "$build/miniram.gz" <<'PY'
import gzip, sys
sys.path.insert(0, '/mnt/g/msm8974/tools')
from pathlib import Path
import subprocess as sp
# Build tiny newc cpio with just "." and "dev" directory (no /init file!).
def hdr(ino, mode, nlink, filesize, name):
    namesz = len(name) + 1
    fields = [ino, mode, 0, 0, nlink, 0, filesize, 0, 0, 0, 0, namesz, 0]
    h = b'070701' + ''.join('%08X' % f for f in fields).encode()
    data = name.encode() + b'\0'
    h += data
    h += b'\0' * ((4 - len(h) % 4) % 4)
    body = b''
    return h, body
out = b''
ino = 1
for name, mode, data in [('.', 0o40755, b''), ('dev', 0o40755, b''), ('TRAILER!!!', 0o0, b'')]:
    h, _ = hdr(ino, mode, 1, len(data), name)
    body = data + b'\0' * ((4 - len(data) % 4) % 4)
    out += h + body
    ino += 1
gz = gzip.compress(out, compresslevel=9, mtime=0)
Path(sys.argv[1]).write_bytes(gz)
print('miniram size:', len(gz))
PY

RAMDISK_SIZE=$(stat -c %s "$build/miniram.gz")
INITRD_START=$((0x02000000))
INITRD_END=$(python3 -c "print(hex($INITRD_START + $RAMDISK_SIZE))")

cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
    -I"$src/include" -I"$src/arch/arm/boot/dts/qcom" \
    "$project/tools/upgrade612/liquid-612-v3.dts" >"$build/liquid-612-v3.pre.dts"
dtc -I dts -O dtb -o "$result/liquid-612-v3.dtb" "$build/liquid-612-v3.pre.dts" 2>"$result/dtc.log"
fdtput -t x "$result/liquid-612-v3.dtb" /chosen linux,initrd-start 0x02000000
fdtput -t x "$result/liquid-612-v3.dtb" /chosen linux,initrd-end "$INITRD_END"
python3 -B "$project/tools/mainline/check_carveouts.py" "$result/liquid-612-v3.dtb" >"$result/carveouts.json"

# Also enable DT fstab readback sanity check
test "$(fdtget -t s "$result/liquid-612-v3.dtb" /firmware/android/fstab/system dev)" = "/dev/block/mmcblk0p12"

make "${args[@]}" -j"${JOBS:-12}" zImage >>"$result/build.log" 2>&1

python3 -B - "$build/arch/arm/boot/zImage" "$result/liquid-612-v3.dtb" "$result/zImage" <<'PY'
import struct, sys
z = open(sys.argv[1], 'rb').read()
d = open(sys.argv[2], 'rb').read()
w = z + d
open(sys.argv[3], 'wb').write(w)
assert struct.unpack('>I', w[len(z):len(z)+4])[0] == 0xD00DFEED
print('appended zImage:', len(z), '+', len(d), '=', len(w))
PY
cp "$build/arch/arm/boot/zImage" "$result/zImage-plain"
cp "$build/miniram.gz" "$result/miniram.gz"
cp "$build/.config" "$result/kernel.config"
cp "$build/include/config/kernel.release" "$result/kernel.release"
cp "$build/System.map" "$result/System.map"

# Pack physical boot.img (for later flashing after verification)
python3 -B - "$project" "$result" <<'PY'
import sys, json
from pathlib import Path
project, result = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(project / 'tools'))
from pack_boot import pack_image, parse_image
_, parts = parse_image(project / 'out/ram11-proof/probe-491873.img')
qcdt = parts[3]
assert qcdt[:4] == b'QCDT'
(result / 'qcdt.img').write_bytes(qcdt)
cmdline = "console=ttyMSM0,115200 init=/init rootfstype=ext4 rw maxcpus=1 cpuidle.off=1 clk_ignore_unused regulator_ignore_unused reboot=w panic=10 loglevel=8 ignore_loglevel androidboot.hardware=qcom androidboot.selinux=permissive enforcing=0"
pack_image(
    kernel_path=result / 'zImage',
    ramdisk_path=result / 'miniram.gz',
    dt_path=result / 'qcdt.img',
    output_path=result / 'boot-612-v3.img',
    cmdline=cmdline,
    kernel_addr=0x8000, ramdisk_addr=0x02000000, tags_addr=0x01e00000, page_size=2048,
    board_name='liquid-msm8974',
)
h, p = parse_image(result / 'boot-612-v3.img')
assert h['id_matches_payload'] and p[3] == qcdt
assert (result / 'boot-612-v3.img').stat().st_size <= 16777216
print('packed boot-612-v3.img size:', (result / 'boot-612-v3.img').stat().st_size)
PY
echo "BUILD_V3_OK"
