#!/usr/bin/env bash
# Run in a private mount namespace. Only the temporary overlay is edited.
set -euo pipefail
export LC_ALL=C
if [[ ${1:-} != --private ]]; then
    exec unshare -m --propagation private bash "$0" --private
fi
project=$(cd "$(dirname "$0")/../.." && pwd)
src=/root/msm8974-hh11/msm8974/work/kernel-8974
work=/root/a11/ram11-proof
build=$work/build
result=$project/out/ram11-proof
cross=/root/gcc48/bin/arm-eabi-
mkdir -p "$build" "$result"
exec 8>"$work/lock"
flock -n 8
overlay=$(mktemp -d "$work/overlay.XXXXXXXX")
cd "$overlay"
# Import only the driver lifetime fixes. No trial layout or block remapping.
files=(arch/arm/mach-msm/{ext-buck-control,gdsc,krait-regulator,krait-regulator-pmic,lpm_levels,msm-pm,rpm-smd}.c init/main.c)
for f in "${files[@]}"; do install -Dm644 "$src/$f" "$f"; done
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
for f in "${files[@]}"; do mount --bind "$overlay/$f" "$src/$f"; done
cp /root/a11/guarded-audit/build/.config "$build/.config"
"$src/scripts/config" --file "$build/.config" --disable MMC --disable MMC_TEST --disable MMC_BLOCK_TEST --disable MMC_BLOCK --disable MMC_MSM --disable MMC_SDHCI --disable MMC_SDHCI_MSM --disable USB_STORAGE --disable MSM_DLOAD_MODE --set-val PANIC_TIMEOUT 5 --set-str LOCALVERSION "-ram11"
args=(-C "$src" O="$build" ARCH=arm CROSS_COMPILE="$cross" CC="${cross}gcc" CONFIG_NO_ERROR_ON_MISMATCH=)
make "${args[@]}" oldconfig </dev/null >"$work/config.log" 2>&1
if grep -Eq '^CONFIG_(MMC|MMC_.+|USB_STORAGE|MSM_DLOAD_MODE)=[ym]' "$build/.config"; then echo "storage configuration invalid"; exit 1; fi
for opt in BLK_DEV_INITRD RD_GZIP ANDROID_RAM_CONSOLE MSM_WATCHDOG_V2 ANDROID_BINDER_IPC USB_G_ANDROID; do
    grep -qx "CONFIG_$opt=y" "$build/.config"
done
make "${args[@]}" -j8 zImage >"$work/kernel.log" 2>&1
(cd "$build" && scripts/mod/modpost -E -o /dev/null vmlinux.o) >"$work/modpost.log" 2>&1
if grep -qiE 'section mismatch|^ERROR:' "$work/modpost.log" "$work/kernel.log"; then exit 1; fi
grep -qw ram11_recover "$build/System.map"
if grep -Eq ' (mmc_blk_probe|mmc_rescan|mmc_start_host|mmc_test_probe|msmsdcc_probe|sdhci_msm_probe|liquid_trial_layout)$' "$build/System.map"; then exit 1; fi
cp "$build/.config" "$result/kernel.config"
cp "$build/arch/arm/boot/zImage" "$result/zImage"
echo "Kernel built. MMC absent. Modpost clean."
