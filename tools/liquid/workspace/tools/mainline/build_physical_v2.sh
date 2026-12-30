#!/usr/bin/env bash
# Build Linux 6.12 for LIQUID physical boot with appended DTB and raw RAM console.
set -euo pipefail
export LC_ALL=C
if [[ ${1:-} != --private ]]; then
    exec unshare -m --propagation private bash "$0" --private
fi
project=$(cd "$(dirname "$0")/../.." && pwd)
src=/root/liquid-mainline/linux
build=/root/liquid-mainline/build-physical-02
result=$project/out/upgrade-612-physical-02
PIN=432e2be01cde748af2e0b1c2288964655cfae005
test "$(git -C "$src" rev-parse HEAD)" = "$PIN"
mkdir -p "$build" "$result"
exec 8>"$build/physical.lock"
flock -n 8
overlay=$(mktemp -d /root/liquid-mainline/physical-overlay-v2.XXXXXXXX)
cleanup() {
    umount "$src/fs/pstore" || true
    case "$overlay" in /root/liquid-mainline/physical-overlay-v2.*) rm -rf -- "$overlay";; esac
}
cp -a "$src/fs/pstore" "$overlay/pstore"
cp "$project/tools/mainline/liquid_legacy_console_v2.c" "$overlay/pstore/"
printf '\nobj-y += liquid_legacy_console_v2.o\n' >>"$overlay/pstore/Makefile"
mount --bind "$overlay/pstore" "$src/fs/pstore"
trap cleanup EXIT

cp /root/liquid-mainline/build-liquid/.config "$build/.config"
CMDLINE_STR="console=ttyGS0 console=lqram maxcpus=1 cpuidle.off=1 clk_ignore_unused regulator_ignore_unused reboot=w panic=5 NODLOAD=1 loglevel=8 ignore_loglevel"
"$src/scripts/config" --file "$build/.config" \
    --set-str LOCALVERSION -liquid-phys2 \
    --enable ARM_APPENDED_DTB --enable ARM_ATAG_DTB_COMPAT \
    --enable ARM_ATAG_DTB_COMPAT_CMDLINE_FROM_BOOTLOADER \
    --enable ATAGS \
    --set-str CMDLINE "$CMDLINE_STR" --enable CMDLINE_FORCE \
    --enable WATCHDOG --enable WATCHDOG_HANDLE_BOOT_ENABLED --enable QCOM_WDT \
    --enable SYSCON_REBOOT_MODE --enable REBOOT_MODE \
    --enable USB_CHIPIDEA --enable USB_CHIPIDEA_UDC --enable USB_CHIPIDEA_MSM \
    --enable USB_GADGET --enable USB_LIBCOMPOSITE \
    --enable USB_G_SERIAL --enable USB_F_ACM --enable USB_F_SERIAL \
    --enable USB_U_SERIAL --enable U_SERIAL_CONSOLE \
    --enable DEVTMPFS --enable DEVTMPFS_MOUNT \
    --disable USB_CONFIGFS_ACM --disable USB_ACM \
    --disable USB_STORAGE --disable USB_UAS --disable USB_MASS_STORAGE \
    --disable USB_CONFIGFS_MASS_STORAGE \
    --disable MMC --disable MMC_SDHCI --disable MMC_SDHCI_PLTFM --disable MMC_SDHCI_MSM \
    --disable CPU_FREQ --disable CPU_IDLE \
    --disable MSM_DLOAD_MODE

export KBUILD_BUILD_USER=liquid KBUILD_BUILD_HOST=offline KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP="$(git -C "$src" show -s --format=%cD HEAD)"
args=(-C "$src" O="$build" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-)
make "${args[@]}" olddefconfig >"$result/build.log" 2>&1

if grep -E '^CONFIG_(MMC|MMC_.+|USB_STORAGE|USB_UAS|USB_CONFIGFS_MASS_STORAGE|USB_MASS_STORAGE|CPU_FREQ|CPU_IDLE)=[ym]' "$build/.config"; then
    echo 'storage or power-transition isolation failed' >&2; exit 1
fi
for kv in \
    "CONFIG_ARM_APPENDED_DTB=y" \
    "CONFIG_ARM_ATAG_DTB_COMPAT=y" \
    "CONFIG_CMDLINE_FORCE=y" \
    "CONFIG_WATCHDOG=y" "CONFIG_QCOM_WDT=y" \
    "CONFIG_SYSCON_REBOOT_MODE=y" \
    "CONFIG_USB_G_SERIAL=y" "CONFIG_USB_F_ACM=y" "CONFIG_USB_CHIPIDEA_MSM=y"; do
    grep -qx "$kv" "$build/.config" || { echo "missing expected config: $kv" >&2; grep -E "^CONFIG_${kv%%=*}" "$build/.config" || true; exit 1; }
done

cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
    -I"$src/include" -I"$src/arch/arm/boot/dts/qcom" \
    "$project/tools/mainline/liquid-ramtest-v2.dts" >"$build/liquid-ramtest-v2.dts"
dtc -I dts -O dtb -o "$result/liquid-ramtest-v2.dtb" "$build/liquid-ramtest-v2.dts" 2>"$result/dtc.log"
python3 -B "$project/tools/mainline/check_carveouts.py" "$result/liquid-ramtest-v2.dtb"
test "$(fdtget -t x "$result/liquid-ramtest-v2.dtb" /memory@0 reg)" = '0 5d00000 ff00000 6e000000'
test "$(fdtget -t x "$result/liquid-ramtest-v2.dtb" /soc/sram@fe805000/reboot-mode offset)" = '65c'
test "$(fdtget -t x "$result/liquid-ramtest-v2.dtb" /soc/sram@fe805000/reboot-mode mode-bootloader)" = '77665500'

make "${args[@]}" -j"${JOBS:-10}" zImage >>"$result/build.log" 2>&1
python3 -B - "$build/arch/arm/boot/zImage" "$result/liquid-ramtest-v2.dtb" "$build/zImage.withdtb" <<'PY'
import struct, sys
z = open(sys.argv[1], 'rb').read()
d = open(sys.argv[2], 'rb').read()
assert len(z) % 4 == 0, f'zImage length {len(z)} is not 4-byte aligned'
w = z + d
open(sys.argv[3], 'wb').write(w)
assert struct.unpack('>I', w[len(z):len(z)+4])[0] == 0xD00DFEED
print('appended zImage size:', len(z), '+ dtb:', len(d), '=', len(w))
PY

cp "$build/zImage.withdtb" "$result/zImage"
cp "$build/arch/arm/boot/zImage" "$result/zImage-plain"
cp "$build/.config" "$result/kernel.config"
cp "$build/include/config/kernel.release" "$result/kernel.release"
cp "$build/System.map" "$result/System.map"
python3 -B - "$result" <<'PY'
import hashlib, json, sys
from pathlib import Path
p = Path(sys.argv[1])
names = ('zImage', 'zImage-plain', 'kernel.config', 'liquid-ramtest-v2.dtb', 'kernel.release')
manifest = {
    'source_commit': '432e2be01cde748af2e0b1c2288964655cfae005',
    'scope': 'Linux 6.12 appended-DTB physical diagnostic with raw RAM console',
    'files': {n: hashlib.sha256((p / n).read_bytes()).hexdigest() for n in names},
    'raw_console': {'address': 0x7fa00000, 'size': 0x100000, 'magic': 'LQ6D',
                    'header': 'u32 magic, u32 write_pos, u32 total_written, u32 reserved'},
    'rescue_seconds': 60, 'hardware_watchdog_seconds': 150,
    'physical_tested': False,
}
(p / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
print(p)
PY
