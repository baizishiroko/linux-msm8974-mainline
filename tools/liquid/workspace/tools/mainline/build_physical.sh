#!/usr/bin/env bash
# Build a separate no-MMC diagnostic using a private source overlay.
set -euo pipefail
export LC_ALL=C
if [[ ${1:-} != --private ]]; then
    exec unshare -m --propagation private bash "$0" --private
fi
project=$(cd "$(dirname "$0")/../.." && pwd)
src=/root/liquid-mainline/linux
build=/root/liquid-mainline/build-physical
result=$project/out/upgrade-612-physical-01
test "$(git -C "$src" rev-parse HEAD)" = 432e2be01cde748af2e0b1c2288964655cfae005
test ! -e "$result"
mkdir -p "$build" "$result"
exec 8>"$build/physical.lock"
flock -n 8
overlay=$(mktemp -d /root/liquid-mainline/physical-overlay.XXXXXXXX)
cleanup() {
    umount "$src/fs/pstore" || return
    case "$overlay" in /root/liquid-mainline/physical-overlay.*) rm -rf -- "$overlay";; esac
}
cp -a "$src/fs/pstore" "$overlay/pstore"
cp "$project/tools/mainline/liquid_legacy_console.c" "$overlay/pstore/"
printf '\nobj-y += liquid_legacy_console.o\n' >>"$overlay/pstore/Makefile"
mount --bind "$overlay/pstore" "$src/fs/pstore"
trap cleanup EXIT
cp /root/liquid-mainline/build-liquid/.config "$build/.config"
"$src/scripts/config" --file "$build/.config" \
    --set-str LOCALVERSION -liquid-ramtest --enable WATCHDOG --enable QCOM_WDT \
    --enable SYSCON_REBOOT_MODE --disable CPU_FREQ --disable CPU_IDLE \
    --disable USB_STORAGE --disable USB_UAS
export KBUILD_BUILD_USER=liquid KBUILD_BUILD_HOST=offline KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP="$(git -C "$src" show -s --format=%cD HEAD)"
args=(-C "$src" O="$build" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-)
make "${args[@]}" olddefconfig >"$result/build.log" 2>&1
if grep -E '^CONFIG_(MMC|MMC_.+|USB_STORAGE|USB_UAS|USB_CONFIGFS_MASS_STORAGE|USB_MASS_STORAGE|CPU_FREQ|CPU_IDLE)=[ym]' "$build/.config"; then
    echo 'storage or power-transition isolation failed' >&2; exit 1
fi
for key in WATCHDOG QCOM_WDT SYSCON_REBOOT_MODE PSTORE_RAM PSTORE_CONSOLE; do
    grep -qx "CONFIG_$key=y" "$build/.config"
done
make "${args[@]}" -j"${JOBS:-10}" zImage >>"$result/build.log" 2>&1
cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
    -I"$src/include" -I"$src/arch/arm/boot/dts/qcom" \
    "$project/tools/mainline/liquid-ramtest.dts" >"$build/liquid-ramtest.dts"
dtc -I dts -O dtb -o "$result/liquid-ramtest.dtb" "$build/liquid-ramtest.dts" 2>"$result/dtc.log"
python3 -B "$project/tools/mainline/check_carveouts.py" "$result/liquid-ramtest.dtb"
test "$(fdtget -tx "$result/liquid-ramtest.dtb" /reserved-memory/liquid-console@7fa00000 reg)" = '7fa00000 100000'
test "$(fdtget -tx "$result/liquid-ramtest.dtb" /soc/sram@fe805000/reboot-mode mode-bootloader)" = '77665500'
cp "$build/arch/arm/boot/zImage" "$result/zImage"
cp "$build/.config" "$result/kernel.config"
cp "$build/include/config/kernel.release" "$result/kernel.release"
cp "$build/System.map" "$result/System.map"
python3 -B - "$result" <<'PY'
import hashlib,json,sys
from pathlib import Path
p=Path(sys.argv[1])
names=('zImage','kernel.config','liquid-ramtest.dtb','kernel.release')
manifest={
    'source_commit':'432e2be01cde748af2e0b1c2288964655cfae005',
    'scope':'Linux 6.12 no-MMC physical RAM diagnostic; not full Android',
    'files':{n:hashlib.sha256((p/n).read_bytes()).hexdigest() for n in names},
    'legacy_console':{'address':0x7fa00000,'size':248*1024,'reserved_size':1024*1024,
                      'ecc_block':128,'ecc_bytes':16,'signature':0x43474244},
    'deadline_seconds':75,'physical_tested':False,
}
(p/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(p)
PY
