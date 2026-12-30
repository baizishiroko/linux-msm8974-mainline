#!/usr/bin/env python3
"""Reproducible LIQUID Android 12 repair image builder."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess as sp
import sys
import time

PROJECT = Path("/mnt/g/msm8974")
BASE_IMG = Path("/root/a12/liquid-a12-02/candidate.img")
A11_IMG = PROJECT / "out/liquid-a11-offline-03/system.raw.img"
# Build and test images live on WSL native ext4 for fast I/O; small artifacts are mirrored to G:.
REVISION = os.environ.get("LIQUID_A12_REVISION", "21")
OUT_DIR = Path(os.environ.get("LIQUID_A12_OUT_DIR", f"/root/out/liquid-a12-{REVISION}"))
OUT_IMG = OUT_DIR / "system-a12-liquid.raw.img"
WORK_IMG = Path(os.environ.get("LIQUID_A12_WORK_IMG", f"/root/a12_work/a12-{REVISION}.raw.img"))
SIZE = 3221225472
SELINUX_CTX = "security.selinux"


def run(cmd, check=True, **kw):
    print("+", " ".join(str(c) for c in cmd)[:180], flush=True)
    return sp.run([str(c) for c in cmd], check=check, **kw)


def get_xattr(path, name=SELINUX_CTX, follow=True):
    try:
        return os.getxattr(path, name, follow_symlinks=follow)
    except OSError:
        return None


def set_xattr(path, name, value, follow=True):
    if value is None:
        return
    try:
        os.setxattr(path, name, value, follow_symlinks=follow)
    except OSError as e:
        print(f"  warn setxattr {path}: {e}")


def label_of(path):
    v = get_xattr(path)
    return v.decode(errors="replace").rstrip("\x00") if v else None


def set_label(path, label, follow=True):
    set_xattr(path, SELINUX_CTX, label.encode() if isinstance(label, str) else label, follow=follow)


def copy2_meta(src, dst):
    src, dst = Path(src), Path(dst)
    if dst.is_symlink() or (dst.exists() and not dst.is_dir()):
        dst.unlink()
    elif dst.exists() and dst.is_dir() and not src.is_dir():
        shutil.rmtree(dst)
    st = src.lstat()
    if stat.S_ISLNK(st.st_mode):
        os.symlink(os.readlink(src), dst)
        for attr in os.listxattr(src, follow_symlinks=False):
            set_xattr(dst, attr, os.getxattr(src, attr, follow_symlinks=False), follow=False)
        os.chown(dst, st.st_uid, st.st_gid, follow_symlinks=False)
        return
    if stat.S_ISDIR(st.st_mode):
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            copy2_meta(src / name, dst / name)
    else:
        shutil.copyfile(src, dst)
        os.chmod(dst, stat.S_IMODE(st.st_mode))
    for attr in os.listxattr(src):
        set_xattr(dst, attr, os.getxattr(src, attr))
    os.chown(dst, st.st_uid, st.st_gid)


def write_preserve(path, text):
    path = Path(path)
    data = text.encode("utf-8")
    with open(path, "wb") as f:
        f.write(data)


def write_new(path, text, mode=0o644, label_from=None, explicit_label=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.encode("utf-8"))
    os.chmod(path, mode)
    os.chown(path, 0, 0)
    lbl = explicit_label or (label_of(label_from) if label_from else None)
    if lbl:
        set_label(path, lbl)


def add_stdio_to_kmsg(rc_text, service_names=None, disable_services=None,
                      enable_services=None, drop_patterns=None):
    disable_services = set(disable_services or set())
    enable_services = set(enable_services or set())
    drop_patterns = list(drop_patterns or [])
    blocks = []
    current = None
    for line in rc_text.splitlines():
        s = line.strip()
        is_header = s.startswith("service ") or (
            line and not line[0].isspace() and s and not s.startswith("#")
        )
        if is_header:
            if current is not None:
                blocks.append(current)
            current = [line] if s.startswith("service ") else None
            if current is None:
                blocks.append([line])
        elif current is not None:
            current.append(line)
        else:
            blocks.append([line])
    if current is not None:
        blocks.append(current)

    final = []
    for blk in blocks:
        if not blk or not re.match(r"^service\s+", blk[0].strip()):
            final.extend(blk)
            continue
        m = re.match(r"^service\s+(\S+)", blk[0].strip())
        name = m.group(1)
        indent = "    "
        for b in blk[1:]:
            if b.startswith(" ") and b.strip():
                indent = b[:len(b) - len(b.lstrip())]
                break
        header = [blk[0]]
        while header[-1].rstrip().endswith("\\"):
            if len(header) >= len(blk):
                raise ValueError(f"Unterminated service command: {name}")
            header.append(blk[len(header)])
        body = []
        for b in blk[len(header):]:
            if any(re.search(p, b) for p in drop_patterns):
                continue
            if name in enable_services and b.strip() == "disabled":
                continue
            if name in disable_services and b.strip() == "disabled":
                continue
            if b.strip() == "stdio_to_kmsg" and any(line.strip() == b.strip() for line in body):
                continue
            body.append(b)
        ins = []
        if service_names is not None and name in service_names and not any(b.strip() == "stdio_to_kmsg" for b in body):
            ins.append(indent + "stdio_to_kmsg")
        if name in disable_services and not any(b.strip() == "disabled" for b in body):
            ins.append(indent + "disabled")
        final.extend(header)
        final.extend(ins)
        final.extend(body)
    return "\n".join(final) + "\n"


def patch_prop_file(path):
    path = Path(path)
    if not path.exists():
        return False
    keys = {
        "persist.sys.usb.config", "ro.adb.secure", "ro.debuggable", "ro.secure",
        "ro.sf.lcd_density", "service.adb.tcp.port", "ro.hardware.egl",
        "ro.hardware.vulkan", "ro.crypto.state", "ro.vndk.lite", "ro.vndk.version",
        "service.sf.prime_shader_cache",
    }
    keep = [ln for ln in path.read_text(errors="replace").splitlines()
            if (ln.split("=", 1)[0].strip() if "=" in ln else "") not in keys]
    for k, v in (
        ("persist.sys.usb.config", "adb"), ("ro.adb.secure", "0"),
        ("ro.debuggable", "1"), ("ro.secure", "0"), ("ro.sf.lcd_density", "240"),
        ("service.adb.tcp.port", "5555"), ("ro.hardware.egl", "swiftshader"),
        ("ro.hardware.vulkan", "pastel"), ("ro.crypto.state", "unencrypted"),
        ("ro.vndk.lite", "false"), ("ro.vndk.version", "30"),
        ("service.sf.prime_shader_cache", "0"),
    ):
        keep.append(f"{k}={v}")
    txt = "\n".join(keep) + "\n"
    if "ro.zygote=" not in txt:
        txt += "ro.zygote=zygote32\n"
    write_preserve(path, txt)
    return True


def find_rc_files(root_dir):
    for dp, dn, fn in os.walk(root_dir):
        for f in sorted(fn):
            if f.endswith(".rc"):
                yield Path(dp) / f


USB_SETUP_SH = r'''#!/system/bin/sh
# LIQUID USB configfs setup: ACM console (ttyGS0) + FunctionFS ADB
mount -t configfs none /config 2>/dev/null || true
if [ ! -d /sys/class/udc ]; then
    echo "LQ_USB_NO_UDC_CLASS" > /dev/kmsg
    exit 0
fi
UDC=""
i=0
while [ $i -lt 20 ]; do
    UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    if [ -n "$UDC" ]; then break; fi
    i=$((i + 1))
    sleep 1
done
if [ -z "$UDC" ]; then
    echo "LQ_USB_NO_UDC_FOUND" > /dev/kmsg
    exit 0
fi
echo "LQ_USB_USING_UDC=$UDC" > /dev/kmsg

G=/config/usb_gadget/g1
if [ ! -d "$G" ]; then
    mkdir -p $G
    mkdir -p $G/strings/0x409
    mkdir -p $G/configs/b.1
    mkdir -p $G/configs/b.1/strings/0x409
fi
echo 0x18d1 > $G/idVendor
echo 0x4ee7 > $G/idProduct
echo 0x0200 > $G/bcdUSB
echo 0x00 > $G/bDeviceClass
echo 0x00 > $G/bDeviceSubClass
echo 0x00 > $G/bDeviceProtocol
SER=$(getprop ro.serialno)
if [ -z "$SER" ]; then SER="LIQUID8974"; fi
echo "$SER" > $G/strings/0x409/serialnumber
echo "Liquid" > $G/strings/0x409/manufacturer
echo "LIQUID ADB ACM" > $G/strings/0x409/product
echo 0x80 > $G/configs/b.1/bmAttributes
echo 500 > $G/configs/b.1/MaxPower

mkdir -p $G/functions/acm.gs0 2>/dev/null
mkdir -p $G/functions/ffs.adb 2>/dev/null
mkdir -p /dev/usb-ffs/adb 2>/dev/null
mount -t functionfs -o uid=2000,gid=2000,mode=0770,rmode=0770,fmode=0660 adb /dev/usb-ffs/adb 2>/dev/null || true

rm -f $G/configs/b.1/f* 2>/dev/null
ln -s ../../functions/acm.gs0 $G/configs/b.1/f1
ln -s ../../functions/ffs.adb $G/configs/b.1/f2
echo "adb_acm" > $G/configs/b.1/strings/0x409/configuration

if [ -f $G/UDC ]; then
    CUR=$(cat $G/UDC 2>/dev/null)
    if [ -n "$CUR" ]; then
        echo "" > $G/UDC 2>/dev/null || true
    fi
fi

setprop sys.usb.configfs 1
setprop sys.usb.config adb
setprop ctl.start adbd

i=0
while [ $i -lt 20 ]; do
    READY=$(getprop sys.usb.ffs.ready)
    if [ "$READY" = "1" ]; then
        echo "LQ_USB_FFS_READY=1" > /dev/kmsg
        break
    fi
    i=$((i + 1))
    sleep 1
done

echo "$UDC" > $G/UDC
RC=$?
echo "LQ_USB_GADGET_BIND_RC=$RC UDC=$UDC" > /dev/kmsg
setprop sys.usb.state adb 2>/dev/null || true
exit 0
'''

LIQUID_RC = r'''# LIQUID MSM8974 A12 bring-up overrides (real properties only)

service liquid_usb_setup /system/bin/sh /vendor/bin/liquid-usb-setup.sh
    class core
    user root
    group root system shell
    seclabel u:r:init:s0
    oneshot
    disabled
    stdio_to_kmsg

service liquid_boot_report /system/bin/sh -c "echo LQ_REAL_GETPROP_BEGIN > /dev/kmsg; getprop >> /dev/kmsg 2>&1; echo LQ_REAL_GETPROP_END > /dev/kmsg"
    class core
    user root
    group root
    seclabel u:r:init:s0
    oneshot
    disabled
    stdio_to_kmsg

service liquid_logcat /system/bin/logcat -b main,system,crash -v threadtime '*:W'
    class late_start
    user root
    group root log
    seclabel u:r:init:s0
    disabled
    stdio_to_kmsg

on early-init
    setprop sys.use_memfd true
    setprop sys.usb.configfs 1
    setprop sys.usb.config none
    mount tmpfs tmpfs /metadata rw nosuid nodev noexec mode=0750
    mkdir /dev/input 0755 root input
    mkdir /dev/socket/pdx 0755 root root
    mkdir /dev/socket/pdx/system 0755 root root
    mkdir /dev/socket/pdx/system/vr 0755 root root
    mkdir /dev/socket/pdx/system/vr/display 0755 root root

on init
    setprop sys.use_memfd true
    setprop sys.usb.configfs 1
    mkdir /dev/input 0755 root input
    mkdir /dev/graphics 0755 root root
    mount tmpfs tmpfs /metadata rw nosuid nodev noexec mode=0750

on post-fs
    setprop sys.use_memfd true
    setprop sys.usb.configfs 1
    mount tmpfs tmpfs /metadata rw nosuid nodev noexec mode=0750
    mkdir /dev/socket/pdx 0755 root root
    mkdir /dev/socket/pdx/system 0755 root root
    mkdir /dev/socket/pdx/system/vr 0755 root root
    mkdir /dev/socket/pdx/system/vr/display 0755 root root

on post-fs-data
    mkdir /dev/socket/pdx 0755 root root
    mkdir /dev/socket/pdx/system 0755 root root
    mkdir /dev/socket/pdx/system/vr 0755 root root
    mkdir /dev/socket/pdx/system/vr/display 0755 root root
    start liquid_logcat

on property:sys.usb.configfs=0
    setprop sys.usb.configfs 1

on property:sys.boot_completed=1
    write /dev/kmsg LQ_ANDROID_BOOT_COMPLETED=1
    start liquid_boot_report
'''

INNER_BUILD = r'''
import os, re, sys, shutil, subprocess as sp
from pathlib import Path
sys.path.insert(0, "/mnt/g/msm8974/tools/upgrade612")
import build_a12_04 as B

work_img = B.WORK_IMG
mnt = Path("/root/a12_work/mnt")
mnt11 = Path("/root/a12_work/mnt11")
mnt.mkdir(parents=True, exist_ok=True)
mnt11.mkdir(parents=True, exist_ok=True)

B.run(["mount", "-o", "loop,rw", str(work_img), str(mnt)])
B.run(["mount", "-o", "loop,ro", str(B.A11_IMG), str(mnt11)])
try:
    vdir = mnt / "vendor"
    if vdir.is_symlink():
        vdir.unlink()
    vdir.mkdir(exist_ok=True)
    for name in os.listdir(mnt11 / "vendor"):
        B.copy2_meta(mnt11 / "vendor" / name, vdir / name)
    for rel in ["recovery-from-boot.p", "etc/init/vendor_flash_recovery.rc"]:
        p = vdir / rel
        if p.exists() or p.is_symlink():
            p.unlink()

    vdis = vdir / "liquid-disabled"
    vdis.mkdir(exist_ok=True)
    B.set_label(vdis, B.label_of(vdir) or "u:object_r:vendor_file:s0")
    vlib_lbl = B.label_of(vdir / "lib/libcutils.so") or "u:object_r:vendor_file:s0"

    added_libs = []
    cache = Path("/root/liq_cache/a11_libs")
    for f in sorted(os.listdir(cache)):
        src = cache / f
        if os.path.isfile(src) and os.path.getsize(src) > 0:
            dst = vdir / "lib" / f
            B.copy2_meta(src, dst)
            B.set_label(dst, vlib_lbl)
            added_libs.append(f)

    def find_real(root, target):
        for dp, dn, fn in os.walk(root):
            if target in fn:
                p = Path(dp) / target
                real = p.resolve()
                if real.exists() and real.is_file() and real.stat().st_size > 0:
                    return real
        return None

    audio_vendor_libs = {
        "android.hardware.audio.common-util.so",
        "android.hardware.audio.common@2.0.so",
        "android.hardware.audio.common@2.0-util.so",
        "android.hardware.audio@2.0.so",
        "android.hardware.audio.effect@2.0.so",
        "android.hidl.memory@1.0.so",
        "libhidlmemory.so",
        "libmedia_helper.so",
        "libeffectsconfig.so",
        "libtinyxml2.so",
    }
    for libname in [
        "libsoftkeymasterdevice.so",
        "libkeymaster_messages.so",
        "libkeymaster_portable.so",
        "libsoft_attestation_cert.so",
        "libpuresoftkeymasterdevice.so",
        "libfmq.so",
        *sorted(audio_vendor_libs),
        "android.hardware.power-V1-ndk_platform.so",
        "android.hardware.keymaster@3.0.so",
        "libvintf.so",
        "libhidl-gen-utils.so",
        "libavservices_minijail.so",
        "libstdc++.so",
    ]:
        if not (vdir / "lib" / libname).exists():
            if libname in {
                "libkeymaster_messages.so",
                "libkeymaster_portable.so",
                "libsoft_attestation_cert.so",
                "libpuresoftkeymasterdevice.so",
                "libstdc++.so",
            }:
                real = mnt11 / "system/lib" / libname
            elif libname == "android.hardware.keymaster@3.0.so":
                real = mnt / "system/system_ext/apex/com.android.vndk.v30/lib" / libname
                if not real.is_file():
                    real = None
            elif libname == "libfmq.so":
                real = mnt / "system/system_ext/apex/com.android.vndk.v30/lib" / libname
            elif libname in audio_vendor_libs:
                real = mnt11 / "system/lib" / libname
            else:
                real = (find_real(mnt / "system/system_ext/apex", libname)
                        or find_real(mnt / "system/apex", libname)
                        or find_real(mnt / "system/lib", libname)
                        or find_real(mnt11 / "system", libname))
            if real:
                dst = vdir / "lib" / libname
                shutil.copyfile(real, dst)
                os.chmod(dst, 0o644)
                B.set_label(dst, vlib_lbl)
                added_libs.append(libname)
    print("Added libs:", added_libs, flush=True)

    # Pre-populate /apex/com.android.runtime so /apex/... interpreter path resolves before apexd
    rt_src = mnt / "system/system_ext/apex/com.android.runtime"
    rt_dst = mnt / "apex/com.android.runtime"
    B.copy2_meta(rt_src, rt_dst)
    lib_lbl = "u:object_r:system_lib_file:s0"
    file_lbl = "u:object_r:system_file:s0"
    for dp, dn, fn in os.walk(rt_dst):
        for d in dn:
            p = Path(dp) / d
            if not p.is_symlink():
                B.set_label(p, file_lbl)
        for f in fn:
            p = Path(dp) / f
            if p.is_symlink():
                continue
            if p.name == "linker" or p.name == "linkerconfig":
                B.set_label(p, "u:object_r:system_linker_exec:s0")
            elif str(p).endswith(".so") or ".so." in str(p):
                B.set_label(p, lib_lbl)
            else:
                B.set_label(p, file_lbl)
    assert (rt_dst / "bin/linker").exists() and (rt_dst / "bin/linker").stat().st_size > 50000
    assert (rt_dst / "lib/bionic/libc.so").exists()

    # Clean vendor fstab: system & userdata are mounted by DT android,fstab in first stage
    B.write_preserve(vdir / "etc/fstab.qcom", (
        "# LIQUID: system and userdata are handled by DT android,fstab first stage.\n"
        "/dev/block/zram0 none swap defaults zramsize=25%,max_comp_streams=4,swapprio=10,notrim\n"
    ))

    for rel in ["system/build.prop", "system/system_ext/etc/build.prop", "system/product/etc/build.prop"]:
        B.patch_prop_file(mnt / rel)
    vndk_nodef = mnt / "system/system_ext/etc/init/init.vndk-nodef.rc"
    B.write_preserve(vndk_nodef, "# LIQUID: vendor blobs require VNDK v30.\n")
    B.write_new(
        mnt / "system/system_ext/etc/init/init.vndk-30.rc",
        "# LIQUID: VNDK v30 is selected by ro.vndk.version=30.\n",
        0o644,
        label_from=vndk_nodef,
    )

    vbp = vdir / "build.prop"
    vlines = []
    if vbp.exists():
        for l in vbp.read_text(errors="replace").splitlines():
            if any(l.startswith(k + "=") for k in ("persist.sys.usb.config", "ro.hardware.gralloc", "ro.hardware.egl", "ro.hardware.vulkan", "ro.vndk.lite", "ro.vndk.version", "service.sf.prime_shader_cache")):
                continue
            vlines.append(l)
    vlines += [
        "persist.sys.usb.config=none", "ro.hardware.gralloc=default",
        "ro.hardware.egl=swiftshader", "ro.hardware.vulkan=pastel",
        "ro.vndk.lite=false",
        "ro.vndk.version=30",
        "service.sf.prime_shader_cache=0",
        "ro.adb.secure=0", "ro.debuggable=1", "ro.secure=0",
    ]
    B.write_new(vbp, "\n".join(vlines) + "\n", 0o644, label_from=vdir / "etc/fstab.qcom")

    # init.qcom.rc: strip legacy USB rc import, strip liquid_usb_logcat, clean mount_all (fstab is already clean)
    qp = vdir / "etc/init/hw/init.qcom.rc"
    qt = qp.read_text(errors="replace").splitlines()
    qout, in_logcat = [], False
    for line in qt:
        s = line.strip()
        if s.startswith("service liquid_usb_logcat "):
            in_logcat = True
            continue
        if in_logcat:
            if line.startswith(" ") or not s:
                continue
            in_logcat = False
        if s.startswith("import ") and "init.qcom.usb.rc" in s:
            qout.append("# LIQUID disabled legacy android_usb rc: " + line)
            continue
        qout.append(line)
    qtxt = B.add_stdio_to_kmsg("\n".join(qout) + "\n", service_names={"qseecomd"}, disable_services={"qseecomd"})
    B.write_preserve(qp, qtxt)
    top_q = vdir / "etc/init/init.qcom.rc"
    if top_q.exists():
        B.write_preserve(top_q, "# LIQUID: hardware actions loaded via /vendor/etc/init/hw/init.qcom.rc.\n")

    # init.usb.rc: configfs=1, no encryption=Require on mkdir, adbd stdio
    iu = mnt / "system/etc/init/hw/init.usb.rc"
    it = iu.read_text(errors="replace")
    it = it.replace("setprop sys.usb.configfs 0", "setprop sys.usb.configfs 1")
    it = it.replace("mkdir /data/adb 0700 root root encryption=Require", "mkdir /data/adb 0700 root root")
    it = B.add_stdio_to_kmsg(it, service_names={"adbd"})
    B.write_preserve(iu, it)

    # Global RC pass
    stdio_services = {
        "surfaceflinger", "audioserver", "cameraserver", "netd", "vold",
        "servicemanager", "hwservicemanager", "adbd", "odsign", "tombstoned",
        "vndservicemanager", "vendor.hwcomposer-2-1", "vendor.gralloc-2-0",
        "vendor.keymaster-3-0", "vendor.power", "vendor.audio-hal", "vendor.audio-hal-4-0-msd",
        "vendor.media.omx", "vendor.drm-hal-1-0", "health-hal-2-1",
        "apexd-bootstrap", "apexd", "servicemanager",
    }
    disable_vendor = {
        "vendor.touch-hal-1-0-samsung", "vendor.trust-hal-1-0",
        "vendor.gnss_service", "vendor.ir-hal-1-0", "vendor.memtrack-hal-1-0",
        "vendor.light-hal-2-0", "qseecomd", "qcamerasvr", "qmuxd",
        "thermal-engine", "adsprpcd", "mpdecision", "vendor.bluetooth-1-0",
    }
    enable_vendor = {"vendor.power"}
    enc_pat = re.compile(r"\s+(encryption=(Require|None|Options)|key=\S+)")
    modified_rc = []
    for root in [mnt / "system/etc/init", vdir / "etc/init"]:
        is_vendor = root == vdir / "etc/init"
        for rcf in B.find_rc_files(root):
            orig = rcf.read_text(errors="replace")
            t = orig
            if rcf.name == "vdc.rc":
                t = "# LIQUID: FDE vdc actions disabled for plain unencrypted userdata.\n"
            lines2 = []
            for l in t.splitlines():
                if l.strip().startswith("mkdir "):
                    l = enc_pat.sub("", l)
                if "zygote" in rcf.name and "abort_fuse" in l:
                    continue
                if l.strip() == "start mpdecision":
                    continue
                lines2.append(l)
            t = "\n".join(lines2) + "\n"
            ld = disable_vendor if is_vendor else {"qseecomd", "wificond"}
            t2 = B.add_stdio_to_kmsg(
                t,
                service_names=stdio_services,
                disable_services=ld,
                enable_services=enable_vendor if is_vendor else None,
            )
            if t2 != orig:
                B.write_preserve(rcf, t2)
                modified_rc.append(str(rcf.relative_to(mnt)))

    # Move broken HW HAL libraries (keep originals in vendor/liquid-disabled)
    moved_hw = []
    hwdir = vdir / "lib/hw"
    for name in sorted(os.listdir(hwdir)):
        low = name.lower()
        if (low.startswith("hwcomposer") and low.endswith(".so")) or name in ("gralloc.msm8974.so", "audio.primary.msm8974.so"):
            shutil.move(str(hwdir / name), str(vdis / name))
            moved_hw.append(name)

    # ueventd permissions for fb / DRM
    uev_src = vdir / "ueventd.rc"
    uev_lines = []
    if uev_src.exists():
        for l in uev_src.read_text(errors="replace").splitlines():
            if l.startswith("/dev/fb"):
                continue
            if l.startswith("/dev/dri/"):
                l = "/dev/dri/* 0666 root graphics"
            uev_lines.append(l)
    uev_lines += ["/dev/fb* 0666 root graphics", "/dev/dri/* 0666 root graphics", "/dev/ttyGS* 0666 root system"]
    B.write_new(vdir / "etc/ueventd.rc", "\n".join(uev_lines) + "\n", 0o644, label_from=vdir / "etc/fstab.qcom")

    # SurfaceFlinger loads EGL drivers from the sphal namespace; vendor/lib/egl
    # is permitted by linkerconfig while /system/lib/egl is not.  The Android 15
    # ARM64 ANGLE binaries are Tag_CPU_arch v8 and raise SIGILL on this ARMv7
    # board.  Use the ARMv7 SwiftShader implementation from the Android 7.1
    # armeabi-v7a emulator image; its ABI dependencies remain available in A12.
    egl_dir = vdir / "lib/egl"
    egl_dir.mkdir(parents=True, exist_ok=True)
    egl_src = Path("/root/a12/swiftshader-arm32-v25")
    for f in ["libEGL_swiftshader.so", "libGLESv2_swiftshader.so", "libGLESv1_CM_swiftshader.so"]:
        dst = egl_dir / f
        shutil.copyfile(egl_src / f, dst)
        os.chmod(dst, 0o644)
        B.set_label(dst, "u:object_r:same_process_hal_file:s0")

    # SwiftShader Vulkan ICD
    vk_src = Path("/var/tmp/libvk_swiftshader_final.so")
    assert vk_src.exists() and vk_src.stat().st_size > 1000000
    vk_vendor = vdir / "lib/hw/vulkan.pastel.so"
    shutil.copyfile(vk_src, vk_vendor)
    os.chmod(vk_vendor, 0o644)
    B.set_label(vk_vendor, "u:object_r:same_process_hal_file:s0")
    sys_hw = mnt / "system/lib/hw"
    sys_hw.mkdir(parents=True, exist_ok=True)
    vk_sys = sys_hw / "vulkan.pastel.so"
    if vk_sys.exists() or vk_sys.is_symlink():
        vk_sys.unlink()
    os.link(vk_vendor, vk_sys)

    # USB setup script & LIQUID rc
    B.write_new(vdir / "bin/liquid-usb-setup.sh", B.USB_SETUP_SH, 0o755, explicit_label=vlib_lbl)
    rc_lbl = B.label_of(vdir / "etc/init/hw/init.qcom.rc") or "u:object_r:vendor_configs_file:s0"
    B.write_new(vdir / "etc/init/liquid-msm8974.rc", B.LIQUID_RC, 0o644, explicit_label=rc_lbl)

    # vendor_file_contexts labels for permissive + future enforcing
    vfc = vdir / "etc/selinux/vendor_file_contexts"
    if vfc.exists():
        vt = vfc.read_text(errors="replace")
        for l in [
            r"/(vendor|system/vendor)/lib(64)?/hw/vulkan\.pastel\.so u:object_r:same_process_hal_file:s0",
            r"/(vendor|system/vendor)/lib(64)?/egl/lib(EGL|GLESv1_CM|GLESv2)_swiftshader\.so u:object_r:same_process_hal_file:s0",
            r"/(vendor|system/vendor)/lib(64)?/hw/audio\.[^/]*\.so u:object_r:same_process_hal_file:s0",
            r"/(vendor|system/vendor)/bin/liquid-usb-setup\.sh u:object_r:vendor_file:s0",
            r"/(vendor|system/vendor)/etc/init/liquid-msm8974\.rc u:object_r:vendor_configs_file:s0",
        ]:
            if l.split()[0] not in vt:
                vt = vt.rstrip() + "\n" + l + "\n"
        B.write_preserve(vfc, vt)

    # Verified precompiled_sepolicy + sha256 files
    se_dir = vdir / "etc/selinux"
    se_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile("/root/a12/test-secilc/precompiled_repaired", se_dir / "precompiled_sepolicy")
    os.chmod(se_dir / "precompiled_sepolicy", 0o644)
    os.chown(se_dir / "precompiled_sepolicy", 0, 2000)
    B.set_label(se_dir / "precompiled_sepolicy", rc_lbl)
    plat_sha = (mnt / "system/etc/selinux/plat_sepolicy_and_mapping.sha256").read_text().strip()
    sysext_sha = (mnt / "system/system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256").read_text().strip()
    B.write_new(se_dir / "precompiled_sepolicy.plat_sepolicy_and_mapping.sha256", plat_sha + "\n", 0o644, explicit_label=rc_lbl)
    B.write_new(se_dir / "precompiled_sepolicy.system_ext_sepolicy_and_mapping.sha256", sysext_sha + "\n", 0o644, explicit_label=rc_lbl)
    B.write_new(se_dir / "plat_sepolicy_vers.txt", "30.0\n", 0o644, explicit_label=rc_lbl)
    for stale in se_dir.glob("precompiled_sepolicy.*_sepolicy_and_mapping.sha256"):
        if stale.name not in (
            "precompiled_sepolicy.plat_sepolicy_and_mapping.sha256",
            "precompiled_sepolicy.system_ext_sepolicy_and_mapping.sha256",
        ):
            stale.unlink()
    # Also remove vendor file_contexts or property files that reference absent mappings? Keep them; loader uses precompiled.
    for f in se_dir.iterdir():
        if f.name.startswith("precompiled_sepolicy") or f.name == "plat_sepolicy_vers.txt":
            os.chown(f, 0, 2000)
            os.chmod(f, 0o644)

    # Fail closed on the exact regressions seen on physical hardware.
    assert "ro.vndk.lite=false" in (mnt / "system/build.prop").read_text()
    assert "ro.vndk.lite=false" in (vdir / "build.prop").read_text()
    assert "ro.vndk.version=30" in (mnt / "system/build.prop").read_text()
    assert "ro.vndk.version=30" in (vdir / "build.prop").read_text()
    assert (mnt / "system/system_ext/etc/init/init.vndk-30.rc").is_file()
    for libname in (
        "libsoftkeymasterdevice.so",
        "libkeymaster_messages.so",
        "libkeymaster_portable.so",
        "libsoft_attestation_cert.so",
        "libpuresoftkeymasterdevice.so",
        "libfmq.so",
        *sorted(audio_vendor_libs),
        "android.hardware.keymaster@3.0.so",
        "libvintf.so",
        "libhidl-gen-utils.so",
        "libavservices_minijail.so",
    ):
        assert (vdir / "lib" / libname).is_file()
    assert (vdir / "lib/libsoftkeymasterdevice.so").stat().st_size == 130112
    assert (
        (vdir / "lib/libfmq.so").stat().st_size
        == (mnt / "system/system_ext/apex/com.android.vndk.v30/lib/libfmq.so").stat().st_size
    )
    for libname in audio_vendor_libs:
        assert (
            (vdir / "lib" / libname).stat().st_size
            == (mnt11 / "system/lib" / libname).stat().st_size
        )
    assert (
        (vdir / "lib/libstdc++.so").stat().st_size
        == (mnt11 / "system/lib/libstdc++.so").stat().st_size
    )
    assert (
        (vdir / "lib/android.hardware.keymaster@3.0.so").stat().st_size
        == (mnt / "system/system_ext/apex/com.android.vndk.v30/lib/android.hardware.keymaster@3.0.so").stat().st_size
    )
    power_rc = (vdir / "etc/init/android.hardware.power-service-qti.rc").read_text()
    assert "disabled" not in power_rc
    for libname in ("libEGL_swiftshader.so", "libGLESv2_swiftshader.so", "libGLESv1_CM_swiftshader.so"):
        assert (vdir / "lib/egl" / libname).is_file()
    nodef = (mnt / "system/system_ext/etc/init/init.vndk-nodef.rc").read_text()
    assert "reboot bootloader" not in nodef
    liquid_rc = (vdir / "etc/init/liquid-msm8974.rc").read_text()
    assert "start liquid_usb_setup" not in liquid_rc
    assert "/metadata rw,nosuid" not in liquid_rc
    assert "/metadata rw nosuid nodev noexec mode=0750" in liquid_rc
    assert "socket pdx/system/vr/display/client" in (mnt / "system/etc/init/surfaceflinger.rc").read_text()
    fstab = (vdir / "etc/fstab.qcom").read_text()
    assert "cache /cache" not in fstab and "userdata /data" not in fstab
    vold_rc = (mnt / "system/etc/init/vold.rc").read_text()
    assert vold_rc.index("--fsck_context") < vold_rc.index("stdio_to_kmsg")

    print("df:\n", sp.check_output(["df", "-h", str(mnt)], text=True), flush=True)
    Path("/root/a12_work/summary.json").write_text(__import__("json").dumps({
        "added_libs": added_libs, "moved_hw": moved_hw,
        "modified_rc_count": len(modified_rc), "modified_rc": modified_rc,
    }, indent=2))
    sp.run(["sync"], check=True)
finally:
    B.run(["umount", str(mnt11)], check=False)
    B.run(["umount", str(mnt)], check=False)
'''


def main():
    t0 = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    Path("/root/a12_work").mkdir(parents=True, exist_ok=True)
    cache_soft = Path("/root/liq_cache/a11_libs/libsoftkeymasterdevice.so")
    if not cache_soft.is_file() or cache_soft.stat().st_size != 130112:
        cache_soft.parent.mkdir(parents=True, exist_ok=True)
        run([
            "debugfs", "-R",
            f"dump /system/lib/libsoftkeymasterdevice.so {cache_soft}",
            "/root/dl/system.img",
        ])
    if WORK_IMG.exists():
        WORK_IMG.unlink()
    print("Copying base image...", flush=True)
    run(["cp", "--sparse=always", str(BASE_IMG), str(WORK_IMG)])
    inner = Path("/root/a12_work/build_inner.py")
    inner.write_text(INNER_BUILD)
    r = sp.run(["unshare", "-m", "--propagation", "private", "python3", "-u", str(inner)],
               capture_output=True, text=True, timeout=900)
    print(r.stdout)
    if r.returncode != 0:
        print("INNER BUILD FAILED:\n", r.stderr[-5000:])
        sys.exit(1)

    r2 = sp.run(["e2fsck", "-fy", str(WORK_IMG)], capture_output=True, text=True)
    print("e2fsck -fy rc:", r2.returncode, r2.stdout[-500:], flush=True)
    if r2.returncode not in (0, 1):
        raise RuntimeError(f"e2fsck failed rc={r2.returncode}")

    print("Writing exact 3 GiB output image...", flush=True)
    with open(WORK_IMG, "rb") as fi, open(OUT_IMG, "wb") as fo:
        remaining = SIZE
        while remaining > 0:
            chunk = fi.read(min(16 * 1024 * 1024, remaining))
            if not chunk:
                fo.write(b"\x00" * remaining)
                break
            fo.write(chunk)
            remaining -= len(chunk)
    os.chmod(OUT_IMG, 0o644)
    r3 = sp.run(["e2fsck", "-fn", str(OUT_IMG)], capture_output=True, text=True)
    print("e2fsck -fn rc:", r3.returncode, r3.stdout[-300:], flush=True)
    h = hashlib.sha256()
    with open(OUT_IMG, "rb") as f:
        while True:
            b = f.read(8 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    summary = json.loads(Path("/root/a12_work/summary.json").read_text())
    summary.update({
        "out_img": str(OUT_IMG), "bytes": OUT_IMG.stat().st_size, "sha256": h.hexdigest(),
        "elapsed_s": round(time.time() - t0, 1), "e2fsck_ro_rc": r3.returncode,
    })
    (OUT_DIR / "build-manifest.json").write_text(json.dumps(summary, indent=2) + "\n")
    summary["revision"] = REVISION
    (OUT_DIR / "build-manifest.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"BUILD_A12_{REVISION}_DONE", json.dumps({k: v for k, v in summary.items() if k != "modified_rc"}), flush=True)


if __name__ == "__main__":
    main()
