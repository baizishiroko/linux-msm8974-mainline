#!/usr/bin/env bash
set -euo pipefail
project=/mnt/g/msm8974
out=$project/out/liquid-a12-03
mkdir -p "$out"
img=$out/system-a12-liquid.raw.img
work=/root/a12_build_work.img

rm -f "$work"
cp --sparse=always /root/a12/liquid-a12-02/candidate.img "$work"

mnt=/tmp/a12_build_mnt
mnt11=/tmp/a11_build_mnt
mkdir -p "$mnt" "$mnt11"
mount -o loop,rw "$work" "$mnt"
mount -o loop,ro "$project/out/liquid-a11-offline-03/system.raw.img" "$mnt11"
cleanup() {
    umount "$mnt11" 2>/dev/null || true
    umount "$mnt" 2>/dev/null || true
}
trap cleanup EXIT

echo "=== Copy vendor tree into /vendor ==="
# vendor dir already exists (empty). Copy vendor contents from A11 vendor (into root/vendor).
cp -a "$mnt11/vendor/." "$mnt/vendor/"
rm -f "$mnt/vendor/recovery-from-boot.p" "$mnt/vendor/etc/init/vendor_flash_recovery.rc"

# Use repaired policy cil files
cp /root/a12/vendor-policy-rebase-01/repaired/vendor/etc/selinux/plat_pub_versioned.cil "$mnt/vendor/etc/selinux/plat_pub_versioned.cil"
cp /root/a12/vendor-policy-rebase-01/repaired/vendor/etc/selinux/vendor_sepolicy.cil "$mnt/vendor/etc/selinux/vendor_sepolicy.cil"

echo "=== Install precompiled_sepolicy + matching sha256 ==="
cp /root/a12/test-secilc/precompiled_repaired "$mnt/vendor/etc/selinux/precompiled_sepolicy"
chmod 0644 "$mnt/vendor/etc/selinux/precompiled_sepolicy"
chown 0:2000 "$mnt/vendor/etc/selinux/precompiled_sepolicy"

plat_sha=$(tr -d '\r\n' < "$mnt/system/etc/selinux/plat_sepolicy_and_mapping.sha256")
sysext_sha=$(tr -d '\r\n' < "$mnt/system/system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256")
printf '%s\n' "$plat_sha" > "$mnt/vendor/etc/selinux/precompiled_sepolicy.plat_sepolicy_and_mapping.sha256"
printf '%s\n' "$sysext_sha" > "$mnt/vendor/etc/selinux/precompiled_sepolicy.system_ext_sepolicy_and_mapping.sha256"
rm -f "$mnt/vendor/etc/selinux/precompiled_sepolicy.product_sepolicy_and_mapping.sha256"
printf '30.0\n' > "$mnt/vendor/etc/selinux/plat_sepolicy_vers.txt"
chmod 0644 "$mnt/vendor/etc/selinux/"*
chown -R 0:2000 "$mnt/vendor/etc/selinux"

# Also place nonplat_property_contexts alias if init looks for it, plus vendor_file_contexts etc already in vendor/etc/selinux.
echo "=== Update build.prop ==="
bp="$mnt/system/build.prop"
sed -i '/^\(persist\.sys\.usb\.config\|ro\.adb\.secure\|ro\.debuggable\|ro\.secure\|ro\.hardware\|ro\.sf\.lcd_density\|ro\.kernel\.qemu\|ro\.boot\.mode\|service\.adb\.root\)=/d' "$bp"
cat >> "$bp" <<'EOF'
persist.sys.usb.config=adb
ro.adb.secure=0
ro.debuggable=1
ro.secure=0
ro.hardware=qcom
ro.sf.lcd_density=480
service.adb.tcp.port=5555
EOF
# Check init.zygote32.rc existence
ls -la "$mnt/system/etc/init/hw/init.zygote32.rc" 2>/dev/null || ls -la "$mnt/system/etc/init/"*zygote* 2>/dev/null || true
if [ -f "$mnt/system/etc/init/hw/init.zygote32.rc" ]; then
    grep -q 'ro.zygote=' "$bp" || echo 'ro.zygote=zygote32' >> "$bp"
fi

# Ensure /vendor/bin/init scripts have permissions
chmod 0755 "$mnt/vendor/bin/"* 2>/dev/null || true
# Make sure /vendor/etc/init is present and executable .rc files are 0644
if [ -d "$mnt/vendor/etc/init" ]; then
    chmod 0644 "$mnt/vendor/etc/init/"*.rc 2>/dev/null || true
fi
# Provide init.msm8974.rc alias if init.qcom.rc is imported by hardware=qcom
if [ -f "$mnt/vendor/etc/init/hw/init.qcom.rc" ] && [ ! -e "$mnt/vendor/etc/init/hw/init.msm8974.rc" ]; then
    ln -sf init.qcom.rc "$mnt/vendor/etc/init/hw/init.msm8974.rc" || cp "$mnt/vendor/etc/init/hw/init.qcom.rc" "$mnt/vendor/etc/init/hw/init.msm8974.rc"
fi
if [ -d "$mnt/vendor/etc/init" ] && [ ! -f "$mnt/vendor/etc/init/init.qcom.rc" ] && [ -f "$mnt/vendor/etc/init/hw/init.qcom.rc" ]; then
    cp "$mnt/vendor/etc/init/hw/init.qcom.rc" "$mnt/vendor/etc/init/init.qcom.rc"
fi

python3 -B "$project/tools/upgrade612/prepare_vendor_bootfix.py" "$mnt"
sync
ls -la "$mnt/vendor/etc/selinux/"
e2fsck -fy "$work" >/dev/null 2>&1 || true
umount "$mnt11"
umount "$mnt"
trap - EXIT

# Exact 3 GiB copy to output
dd if="$work" of="$img" bs=16M oflag=direct status=progress
truncate -s 3221225472 "$img"
chmod 0644 "$img"
e2fsck -fn "$img"
echo "A12_SYSTEM_READY: $img"
