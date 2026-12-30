#!/usr/bin/env bash
# Build the 3.4.113 RAM Console diagnostic kernel in a private mount namespace.
set -euo pipefail
export LC_ALL=C
if [[ ${1:-} != --private ]]; then
    exec unshare -m --propagation private bash "$0" --private
fi
project=$(cd "$(dirname "$0")/../.." && pwd)
src=/root/msm8974-hh11/msm8974/work/kernel-8974
work=/root/a11/ramconsole-diag-01
build=$work/build
result=$project/out/ramconsole-diag-01
cross=/root/gcc48/bin/arm-eabi-
board_src=/root/a11/msm8974-34133-overlay2/arch/arm/mach-msm/board-8974.c
board_base_sha=33215541f1cddcb42511001900879fe901343f8534f057d405daff219bb852a3
board_diag_sha=d7643fd6ab0b1ddcd11f2b48a1c15da2e0eb45454b7ec5aa4b488d31353f8668
mkdir -p "$build" "$result"
exec 8>"$work/lock"
flock -n 8
[[ $(sha256sum "$src/arch/arm/mach-msm/board-8974.c" | awk '{print $1}') == "$board_base_sha" ]]
[[ $(sha256sum "$board_src" | awk '{print $1}') == "$board_diag_sha" ]]
overlay=$(mktemp -d "$work/overlay.XXXXXXXX")
cd "$overlay"
files=(arch/arm/mach-msm/{ext-buck-control,gdsc,krait-regulator,krait-regulator-pmic,lpm_levels,msm-pm,rpm-smd}.c init/main.c)
for f in "${files[@]}"; do install -Dm644 "$src/$f" "$f"; done
install -Dm644 "$board_src" arch/arm/mach-msm/board-8974.c
sed -n '/^--- a\/arch\/arm\/mach-msm\/ext-buck-control\.c/,$p' "$project/tools/liquid_guarded_kernel.patch" | patch --batch --fuzz=0 -p1
cat >> init/main.c <<'EOF'

/* No dependency on storage probing, userspace or a filesystem mount. */
#include <linux/reboot.h>
#include <linux/workqueue.h>
static void ram11_recover(struct work_struct *work)
{
    pr_emerg("RAM11: kernel deadline, restarting to bootloader\n");
    machine_restart("bootloader");
}
static DECLARE_DELAYED_WORK(ram11_deadline, ram11_recover);
static int __init ram11_arm_deadline(void)
{
    schedule_delayed_work(&ram11_deadline, 85 * HZ);
    pr_notice("RAM11: rescue deadline armed\n");
    return 0;
}
core_initcall(ram11_arm_deadline);
EOF
for f in "${files[@]}" arch/arm/mach-msm/board-8974.c; do mount --bind "$overlay/$f" "$src/$f"; done
cp /root/a11/guarded-audit/build/.config "$build/.config"
"$src/scripts/config" --file "$build/.config" --disable MMC --disable MMC_TEST --disable MMC_BLOCK_TEST --disable MMC_BLOCK --disable MMC_MSM --disable MMC_SDHCI --disable MMC_SDHCI_MSM --disable USB_STORAGE --disable MSM_DLOAD_MODE --set-val PANIC_TIMEOUT 5 --set-str LOCALVERSION "-ramdiag"
args=(-C "$src" O="$build" ARCH=arm CROSS_COMPILE="$cross" CC="${cross}gcc" CONFIG_NO_ERROR_ON_MISMATCH=)
make "${args[@]}" oldconfig </dev/null >"$work/config.log" 2>&1
if grep -Eq '^CONFIG_(MMC|MMC_.+|USB_STORAGE|MSM_DLOAD_MODE)=[ym]' "$build/.config"; then echo "storage configuration invalid"; exit 1; fi
for opt in ARCH_MSM8974 BLK_DEV_INITRD RD_GZIP ANDROID_PERSISTENT_RAM ANDROID_RAM_CONSOLE MSM_WATCHDOG_V2 ANDROID_BINDER_IPC USB_G_ANDROID; do
    grep -qx "CONFIG_$opt=y" "$build/.config"
done
make "${args[@]}" -j8 zImage >"$work/kernel.log" 2>&1
(cd "$build" && scripts/mod/modpost -E -o /dev/null vmlinux.o) >"$work/modpost.log" 2>&1
if grep -qiE 'section mismatch|^ERROR:' "$work/modpost.log" "$work/kernel.log"; then exit 1; fi
grep -qx '#define UTS_RELEASE "3.4.113-ramdiag"' "$build/include/generated/utsrelease.h"
for sym in add_ramconsole_devices ram_console_probe persistent_ram_early_init ram11_recover; do
    grep -qw "$sym" "$build/System.map"
done
if grep -Eq ' (mmc_blk_probe|mmc_rescan|mmc_start_host|mmc_test_probe|msmsdcc_probe|sdhci_msm_probe|liquid_trial_layout)$' "$build/System.map"; then exit 1; fi
cp "$build/.config" "$result/kernel.config"
cp "$build/arch/arm/boot/zImage" "$result/zImage"
sha256sum "$build/arch/arm/boot/zImage" "$build/.config" > "$result/sha256.txt"
echo "RAM Console diagnostic kernel built. MMC absent. Modpost clean."
