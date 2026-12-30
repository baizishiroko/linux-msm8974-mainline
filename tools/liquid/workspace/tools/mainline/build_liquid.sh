#!/usr/bin/env bash
# Independent ARMv7 multi-platform build. No device I/O or legacy source writes.
set -euo pipefail
export LC_ALL=C
SRC=/root/liquid-mainline/linux
BUILD=/root/liquid-mainline/build-liquid
CROSS=arm-linux-gnueabihf-
HERE=$(cd "$(dirname "$0")" && pwd)
python3 -B "$HERE/prepare_liquid.py"
mkdir -p "$BUILD"
export KBUILD_BUILD_TIMESTAMP="$(git -C "$SRC" show -s --format=%cD HEAD)"
export KBUILD_BUILD_USER=liquid KBUILD_BUILD_HOST=offline KBUILD_BUILD_VERSION=1
build() { make -C "$SRC" O="$BUILD" ARCH=arm CROSS_COMPILE="$CROSS" "$@"; }
# Reset stale Kconfig choices, then check the resolved config, not the requests.
build msm8974_defconfig
"$SRC/scripts/config" --file "$BUILD/.config" \
    --set-str LOCALVERSION -liquid-mainline \
    --enable SECURITY --enable SECURITYFS --enable AUDIT --enable NETWORK_SECMARK \
    --enable SECURITY_NETWORK --enable SECURITY_NETWORK_XFRM --enable SECURITY_PATH \
    --enable SECURITY_SELINUX --disable SECURITY_SELINUX_BOOTPARAM \
    --disable SECURITY_SELINUX_DEVELOP --enable SECURITY_SELINUX_AVC_STATS \
    --disable DEFAULT_SECURITY_DAC --enable DEFAULT_SECURITY_SELINUX \
    --set-str LSM 'landlock,lockdown,yama,integrity,selinux,bpf' \
    --enable ANDROID_BINDER_IPC --enable ANDROID_BINDERFS \
    --set-str ANDROID_BINDER_DEVICES 'binder,hwbinder,vndbinder' \
    --enable BLK_DEV_LOOP --enable BLK_DEV_DM --enable DM_VERITY --enable FUSE_FS \
    --enable DMABUF_HEAPS --enable DMABUF_HEAPS_SYSTEM \
    --enable TOUCHSCREEN_ATMEL_MXT --enable INPUT_EVDEV \
    --enable PSTORE --enable PSTORE_RAM --enable PSTORE_CONSOLE --enable PSTORE_PMSG \
    --enable ZRAM --disable ZRAM_WRITEBACK --disable ZRAM_MEMORY_TRACKING \
    --enable ARCH_VIRT --enable SERIAL_AMBA_PL011 --enable SERIAL_AMBA_PL011_CONSOLE \
    --enable VIRTIO_MMIO --enable VIRTIO_BLK \
    --disable MMC --disable MMC_BLOCK --disable MMC_SDHCI --disable MMC_SDHCI_MSM \
    --disable BLK_DEV_NBD --disable USB_CONFIGFS_MASS_STORAGE --disable USB_MASS_STORAGE --disable DRM_MSM
build olddefconfig
# The MSM8974 defconfig pre-creates 16 network disks even with no NIC attached.
if grep -E '^CONFIG_(MMC|MMC_.+|BLK_DEV_NBD|USB_CONFIGFS_MASS_STORAGE|USB_MASS_STORAGE|DRM_MSM|DEFAULT_SECURITY_DAC|SECURITY_SELINUX_DEVELOP|SECURITY_SELINUX_BOOTPARAM)=[ym]' "$BUILD/.config"; then
    echo 'isolation or security config failed' >&2; exit 1
fi
for option in ARCH_QCOM ANDROID_BINDER_IPC ANDROID_BINDERFS SECURITY_SELINUX DEFAULT_SECURITY_SELINUX \
    TOUCHSCREEN_ATMEL_MXT PSTORE PSTORE_RAM SERIAL_MSM_CONSOLE I2C_QUP ZRAM EXT4_FS_SECURITY \
    BLK_DEV_LOOP BLK_DEV_DM DM_VERITY FUSE_FS DMABUF_HEAPS_SYSTEM BLK_DEV_INITRD RD_GZIP \
    ARCH_VIRT ARM_PSCI SERIAL_AMBA_PL011_CONSOLE VIRTIO_MMIO VIRTIO_BLK; do
    grep -qx "CONFIG_$option=y" "$BUILD/.config" || { echo "missing built-in: $option" >&2; exit 1; }
done
grep -qx 'CONFIG_ANDROID_BINDER_DEVICES="binder,hwbinder,vndbinder"' "$BUILD/.config"
grep -Eq '^CONFIG_LSM="([^,"]+,)*selinux(,[^,"]+)*"$' "$BUILD/.config"
# The board uses a separate DT. Never append data to the make-owned zImage.
build qcom/qcom-msm8974-liquid.dtb
DTB="$BUILD/arch/arm/boot/dts/qcom/qcom-msm8974-liquid.dtb"
test "$(fdtget "$DTB" /aliases serial0)" = /soc/serial@f991e000
# The entire historical PIL + QSEE + SoC carveout must be unavailable to Linux.
python3 -B "$HERE/check_carveouts.py" "$DTB"
for node in /soc/mmc@{f9824900,f9864900,f98a4900} /soc/display-subsystem@fd900000 /soc/i2c@f9924000 \
    /vreg-boost /vreg-vph-pwr /remoteproc/smd-edge/rpm-requests/regulators-{0,1}; do
    test "$(fdtget "$DTB" "$node" status)" = disabled || { echo "not disabled: $node" >&2; exit 1; }
done
build -j"${JOBS:-10}" zImage modules
sha256sum "$BUILD/arch/arm/boot/zImage" "$DTB" "$BUILD/.config"
