#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} != --private ]]; then
    exec unshare -m --propagation private bash "$0" --private
fi
export LC_ALL=C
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
    umount "$src/drivers/usb/dwc3/dwc3-qcom.c" 2>/dev/null || true
    umount "$src/drivers/mmc/host/Kconfig" 2>/dev/null || true
    umount "$src/drivers/pmdomain/qcom/Kconfig" 2>/dev/null || true
    umount "$src/fs/pstore" 2>/dev/null || true
    case "$overlay" in /root/liquid-mainline/overlay-v3.*) rm -rf -- "$overlay";; esac
}
trap cleanup EXIT
cp -a "$src/fs/pstore" "$overlay/pstore"
cp "$project/tools/upgrade612/liquid_v3_rescue.c" "$overlay/pstore/"
cp "$project/tools/upgrade612/liquid_v3_lqram.c" "$overlay/pstore/"
cp "$project/tools/upgrade612/liquid_v4_usb.c" "$overlay/pstore/"
printf '\nobj-y += liquid_v3_rescue.o\nobj-y += liquid_v3_lqram.o\nobj-y += liquid_v4_usb.o\n' >>"$overlay/pstore/Makefile"
mount --bind "$overlay/pstore" "$src/fs/pstore"
python3 -B "$project/tools/upgrade612/prepare_opp_deps.py" "$src" "$overlay"
mount --bind "$overlay/mmc-host.Kconfig" "$src/drivers/mmc/host/Kconfig"
mount --bind "$overlay/qcom-pmdomain.Kconfig" "$src/drivers/pmdomain/qcom/Kconfig"
mount --bind "$overlay/dwc3-qcom.c" "$src/drivers/usb/dwc3/dwc3-qcom.c"

if [[ ! -f "$build/.config" ]]; then
    cp /root/liquid-mainline/build-liquid/.config "$build/.config"
fi
CMDLINE_STR="console=lqram console=ttyGS0,115200 root=/dev/mmcblk0p12 rootfstype=ext4 rootwait ro rootflags=noload init=/init maxcpus=1 cpuidle.off=1 clk_ignore_unused regulator_ignore_unused reboot=w panic=10 loglevel=8 ignore_loglevel androidboot.hardware=qcom androidboot.selinux=permissive selinux=1 enforcing=0 gserial.use_acm=1"

scripts_cfg="$src/scripts/config --file $build/.config"
CMDLINE_STR+=' dyndbg="file drivers/usb/dwc3/gadget.c +p"'
$scripts_cfg \
    --set-str LOCALVERSION -liquid-v5h \
    --set-str CMDLINE "$CMDLINE_STR" --enable CMDLINE_FORCE \
    --enable ARM_APPENDED_DTB --enable ATAGS --disable ARM_ATAG_DTB_COMPAT \
    --disable ARM_ATAG_DTB_COMPAT_CMDLINE_FROM_BOOTLOADER \
    --disable ARM_ATAG_DTB_COMPAT_CMDLINE_EXTEND \
    --disable ARM_ATAG_DTB_COMPAT_CMDLINE_FORCE \
    --enable SERIAL_MSM --enable SERIAL_MSM_CONSOLE \
    --enable MMC --enable MMC_BLOCK --set-val MMC_BLOCK_MINORS 32 \
    --enable MMC_SDHCI --enable MMC_SDHCI_PLTFM --enable MMC_SDHCI_MSM \
    --disable MMC_SDHCI_PCI --disable MMC_DEBUG \
    --enable EXT4_FS --enable TMPFS \
    --enable DEVTMPFS --enable DEVTMPFS_MOUNT \
    --enable SECURITY_SELINUX --enable SECURITY_SELINUX_DEVELOP \
    --enable SECURITY_SELINUX_BOOTPARAM --disable SECURITY_SELINUX_DISABLE \
    --set-str LSM "selinux" \
    --enable ANDROID_BINDER_IPC --enable ANDROID_BINDERFS \
    --set-str ANDROID_BINDER_DEVICES "binder,hwbinder,vndbinder" \
    --enable USB --enable USB_GADGET --enable USB_DWC3 --enable USB_DWC3_QCOM \
    --enable USB_DWC3_GADGET --enable USB_DWC3_DUAL_ROLE --disable USB_DWC3_HOST \
    --enable USB_LIBCOMPOSITE --enable USB_CONFIGFS \
    --enable USB_CONFIGFS_ACM --enable USB_CONFIGFS_F_FS \
    --enable USB_F_ACM --enable USB_F_FS --enable USB_U_SERIAL \
    --enable USB_G_SERIAL --enable U_SERIAL_CONSOLE \
    --enable USB_F_SERIAL --enable USB_CONFIGFS_SERIAL \
    --disable USB_CONFIGFS_MASS_STORAGE --disable USB_MASS_STORAGE --disable USB_STORAGE --disable USB_UAS \
    --disable USB_CHIPIDEA --disable USB_CHIPIDEA_UDC --disable USB_CHIPIDEA_HOST \
    --enable POWER_RESET_QCOM_PON --enable SYSCON_REBOOT_MODE --enable REBOOT_MODE \
    --enable QCOM_RPMPD --enable REGULATOR_QCOM_SPMI --enable REGULATOR_QCOM_RPM \
    --enable COMMON_CLK_QCOM --enable MSM_MMCC_8974 \
    --enable INTERCONNECT_QCOM --enable INTERCONNECT_QCOM_MSM8974 \
    --enable WATCHDOG --enable QCOM_WDT \
    --disable MSM_DLOAD_MODE --disable PSTORE_RAM --disable PSTORE_CONSOLE \
    --disable CPU_FREQ --disable CPU_IDLE \
    --disable MODULES --disable DRM --disable MDSS_MDP --enable BLK_DEV_INITRD

export KBUILD_BUILD_USER=liquid KBUILD_BUILD_HOST=offline KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP="$(git -C "$src" show -s --format=%cD HEAD)"
args=(-C "$src" O="$build" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-)
make "${args[@]}" olddefconfig >"$result/build.log" 2>&1

grep -qx '# CONFIG_ARM_ATAG_DTB_COMPAT is not set' "$build/.config" || { echo "ARM_ATAG_DTB_COMPAT still on" >&2; exit 1; }
for kv in \
    "CONFIG_ARM_APPENDED_DTB=y" "CONFIG_CMDLINE_FORCE=y" \
    "CONFIG_MMC=y" "CONFIG_MMC_SDHCI=y" "CONFIG_MMC_SDHCI_MSM=y" "CONFIG_MMC_BLOCK=y" \
    "CONFIG_EXT4_FS=y" "CONFIG_SERIAL_MSM=y" "CONFIG_SERIAL_MSM_CONSOLE=y" \
    "CONFIG_SECURITY_SELINUX=y" "CONFIG_SECURITY_SELINUX_BOOTPARAM=y" \
    "CONFIG_USB_DWC3_QCOM=y" "CONFIG_USB_GADGET=y" "CONFIG_USB_CONFIGFS_F_FS=y" \
    "CONFIG_USB_G_SERIAL=y" "CONFIG_ANDROID_BINDER_IPC=y" "CONFIG_DEVTMPFS_MOUNT=y" \
    "CONFIG_PM_OPP=y"; do
    grep -qx "$kv" "$build/.config" || { echo "missing $kv" >&2; grep "${kv%%=*}" "$build/.config" >&2 || true; exit 1; }
done

python3 -B - "$build/miniram.gz" <<'PY'
import gzip, sys
from pathlib import Path
def hdr(ino, mode, nlink, filesize, name):
    namesz = len(name) + 1
    fields = [ino, mode, 0, 0, nlink, 0, filesize, 0, 0, 0, 0, namesz, 0]
    h = b'070701' + ''.join('%08X' % f for f in fields).encode()
    h += (name.encode() + b'\0')
    h += b'\0' * ((4 - len(h) % 4) % 4)
    return h
out = b''
ino = 1
for name, mode in [('.', 0o40755), ('dev', 0o40755), ('TRAILER!!!', 0o0)]:
    out += hdr(ino, mode, 1, 0, name)
    ino += 1
gz = gzip.compress(out, compresslevel=9, mtime=0)
Path(sys.argv[1]).write_bytes(gz)
print('miniram size:', len(gz))
PY

RAMDISK_SIZE=$(stat -c %s "$build/miniram.gz")
INITRD_END=$(python3 -c "print(hex(0x02000000 + $RAMDISK_SIZE))")

cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
    -I"$src/include" -I"$src/arch/arm/boot/dts/qcom" \
    "$project/tools/upgrade612/liquid-612-v3.dts" >"$build/liquid-612-v3.pre.dts"
dtc -I dts -O dtb -o "$result/liquid-612-v3.dtb" "$build/liquid-612-v3.pre.dts" 2>"$result/dtc.log"
fdtput -t x "$result/liquid-612-v3.dtb" /chosen linux,initrd-start 0x02000000
fdtput -t x "$result/liquid-612-v3.dtb" /chosen linux,initrd-end "$INITRD_END"
python3 -B "$project/tools/mainline/check_carveouts.py" "$result/liquid-612-v3.dtb" >"$result/carveouts.json"
test "$(fdtget -t s "$result/liquid-612-v3.dtb" /firmware/android/fstab/system dev)" = "/dev/block/platform/soc/f9824900.mmc/by-name/system"

make "${args[@]}" -j16 zImage >>"$result/build.log" 2>&1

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

python3 -B - "$project" "$result" <<'PY'
import sys
from pathlib import Path
project, result = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(project / 'tools'))
from pack_boot import pack_image, parse_image
_, parts = parse_image(project / 'out/ram11-proof/probe-491873.img')
qcdt = parts[3]
assert qcdt[:4] == b'QCDT'
(result / 'qcdt.img').write_bytes(qcdt)
cmdline = "console=lqram console=ttyGS0,115200 root=/dev/mmcblk0p12 rootfstype=ext4 rootwait ro rootflags=noload init=/init maxcpus=1 cpuidle.off=1 clk_ignore_unused regulator_ignore_unused reboot=w panic=10 loglevel=8 ignore_loglevel androidboot.hardware=qcom androidboot.selinux=permissive selinux=1 enforcing=0 gserial.use_acm=1"
cmdline += ' dyndbg="file drivers/usb/dwc3/gadget.c +p"'
pack_image(
    kernel_path=result / 'zImage',
    ramdisk_path=result / 'miniram.gz',
    dt_path=result / 'qcdt.img',
    output_path=result / 'boot-612-v5h.img',
    cmdline=cmdline,
    kernel_addr=0x8000, ramdisk_addr=0x02000000, tags_addr=0x01e00000, page_size=2048,
    board_name='liquid-msm8974',
)
h, p = parse_image(result / 'boot-612-v5h.img')
assert h['id_matches_payload'] and p[3] == qcdt
assert (result / 'boot-612-v5h.img').stat().st_size <= 16777216
assert h['cmdline'] == cmdline
print('packed boot-612-v5h.img size:', (result / 'boot-612-v5h.img').stat().st_size)
PY
echo "BUILD_V5H_OK"
