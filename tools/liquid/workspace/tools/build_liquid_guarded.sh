#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C
if [[ ${1:-} != --isolated ]]; then
    exec unshare --mount --propagation private bash "$0" --isolated
fi
tools=$(cd "$(dirname "$0")" && pwd)
source_tree=/root/msm8974-hh11/msm8974/work/kernel-8974
work=/root/a11/guarded-audit
build=$work/build
result=$tools/../out/guarded-offline
cross=/root/gcc48/bin/arm-eabi-
mkdir -p "$build" "$result"
exec 9>"$work/build.lock"
flock -n 9
overlay=$(mktemp -d "$work/sources.XXXXXX")
sources=(block/partitions/efi.c block/blk-core.c drivers/mmc/card/block.c
         arch/arm/mach-msm/{restart,ext-buck-control,gdsc,krait-regulator,krait-regulator-pmic,lpm_levels,msm-pm,rpm-smd}.c)
for target in "${sources[@]}"; do
    install -D -m 644 "$source_tree/$target" "$overlay/$target"
done
patch --batch --fuzz=0 -d "$overlay" -p1 < "$tools/liquid_guarded_kernel.patch"
for target in "${sources[@]}"; do
    mount --bind "$overlay/$target" "$source_tree/$target"
done
cp /root/msm8974-hh11/kout-a11v3/.config "$build/.config"
"$source_tree/scripts/config" --file "$build/.config" --set-val LOG_BUF_SHIFT 20 --enable CPUSETS --enable PROC_PID_CPUSET --enable BLK_CGROUP
make_args=(-C "$source_tree" O="$build" ARCH=arm CROSS_COMPILE="$cross" CC="${cross}gcc" CONFIG_NO_ERROR_ON_MISMATCH=)
make "${make_args[@]}" oldconfig </dev/null > "$work/config.log" 2>&1
for option in CPUSETS BLK_CGROUP EFI_PARTITION EXT4_FS RD_XZ PROC_DEVICETREE BLK_DEV_DM ANDROID_RAM_CONSOLE; do
    grep -qx "CONFIG_$option=y" "$build/.config"
done
if ! make "${make_args[@]}" -j6 zImage > "$work/kernel.log" 2>&1; then
    tail -40 "$work/kernel.log"
    exit 1
fi
(cd "$build" && scripts/mod/modpost -E -o /dev/null vmlinux.o) > "$work/modpost.log" 2>&1
if grep -iE "section mismatch|^ERROR:" "$work/modpost.log" "$work/kernel.log"; then
    exit 1
fi
grep -w liquid_trial_timeout "$build/System.map"
grep -w liquid_trial_ready "$build/System.map"
kernel=$build/arch/arm/boot/zImage
ramdisk=/root/dl/klte_boot_dir/ramdisk.img
dt=/root/a11/liquid-a11-v1fmt.qcdt
image=$work/boot-guarded.img
cmdline=$(python3 -c 'import json;print(json.load(open("/root/a11/lineage18-boot-check/header.json"))["cmdline"])')
python3 "$tools/pack_boot.py" pack --kernel "$kernel" --ramdisk "$ramdisk" --dt "$dt" \
    --cmdline "$cmdline androidboot.liquid_trial=1" --kernel-addr 0x8000 --ramdisk-addr 0x2000000 \
    --tags-addr 0x1e00000 --page-size 2048 --image-size 16777216 --out "$image"
python3 "$tools/pack_boot.py" unpack "$image" "$work/verify" >/dev/null
python3 -c 'import json,sys; header=json.load(open(sys.argv[1])); assert header["id_matches_payload"] and header["image_size"]==16777216 and header["cmdline"].endswith(" androidboot.liquid_trial=1")' "$work/verify/header.json"
cmp "$kernel" "$work/verify/kernel.bin"
cmp "$ramdisk" "$work/verify/ramdisk.img"
cmp "$dt" "$work/verify/dt.img"
cp "$build/.config" "$result/kernel.config"
cp "$image" "$work/kernel.log" "$work/modpost.log" "$work/verify/header.json" "$result/"
(cd "$result" && sha256sum boot-guarded.img kernel.config | tee boot.sha256)
