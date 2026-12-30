"""Package only whitelisted Android 11 binaries and their dependency closure."""
import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess as sp
import tempfile
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--exercise-deadline", action="store_true",
                    help="Let the independent kernel deadline return to the bootloader")
options_in = parser.parse_args()
project = Path(__file__).resolve().parents[2]
os.chdir(project)
work = Path("/root/a11/ram11-proof")
work.mkdir(parents=True, exist_ok=True)
root = Path(tempfile.mkdtemp(dir=work, prefix="ramdisk."))
out = project / "out/ram11-proof"
out.mkdir(exist_ok=True)
src = Path("/mnt/lineage-liquid-gsi")
runtime = src / "system/system_ext/apex/com.android.runtime"
tag = secrets.token_hex(3).upper()


def check(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def command(*args, **kw):
    return sp.check_output(list(map(str, args)), **kw)


def verify_image(p, table):
    expected = table[p.as_posix()]
    check(p.stat().st_size == int(expected["bytes"]) and digest(p) == expected["sha256"].lower(),
          "historical image mismatch: " + p.name)


with open("out/liquid-audit-20261228-0042/image-inventory.csv", encoding="utf-8-sig") as f:
    history = {row["path"]: row for row in csv.DictReader(f)}
baseline = Path("out/boot-hh11edp-jb43-edp.img")
verify_image(baseline, history)
options = command("findmnt", "-n", "-o", "OPTIONS", src, text=True).strip().split(",")
loop = command("findmnt", "-n", "-o", "SOURCE", src, text=True).strip()
check("ro" in options and "norecovery" in options and re.fullmatch(r"/dev/loop\d+", loop),
      "read-only image mount required")
expected = history["out/system-lineage18-liquid.raw.img"]
check(command("blockdev", "--getro", loop).strip() == b"1", "loop not read-only")
check(int(command("blockdev", "--getsize64", loop)) == int(expected["bytes"]), "loop size")
check(digest(Path(loop)) == expected["sha256"].lower(), "mounted source hash mismatch")
props = (src / "system/build.prop").read_text().splitlines()
check("ro.build.version.release=11" in props and "ro.build.version.sdk=30" in props and
      any(p.startswith("ro.lineage.version=18.1-") for p in props), "not Android 11")
for d in ("dev", "dev/socket", "proc", "sys", "system/bin", "system/lib", "data", "tmp", "linkerconfig",
          "apex/com.android.runtime/bin", "apex/com.android.runtime/lib/bionic"):
    (root / d).mkdir(exist_ok=True, parents=True)
for name, minor in (("null", 3), ("zero", 5), ("random", 8), ("urandom", 9), ("kmsg", 11)):
    os.mknod(root / "dev" / name, stat.S_IFCHR | 0o600, os.makedev(1, minor))
os.mknod(root / "dev/console", stat.S_IFCHR | 0o600, os.makedev(5, 1))
(root / "sample").write_bytes(b"abc")
contexts = {}
for part, location in (("plat", "system"), ("system_ext", "system/system_ext"), ("vendor", "vendor")):
    name = part + "_service_contexts"
    p = src / location / "etc/selinux" / name
    dest = root / ("system" if part == "plat" else part) / "etc/selinux" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    check(p.is_file() and not p.is_symlink(), "missing " + name)
    shutil.copyfile(p, dest)
    contexts[name] = digest(dest)
programs = ["sh", "toybox", "service", "servicemanager"]
pending = [(src / "system/bin" / n, "system/bin/" + n) for n in programs]
pending.append((runtime / "bin/linker", "apex/com.android.runtime/bin/linker"))
(root / "system/bin/linker").symlink_to("../../apex/com.android.runtime/bin/linker")
copied = {}
while pending:
    p, rel = pending.pop(0)
    if rel in copied:
        continue
    check(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(src),
          "unexpected dependency " + p.name)
    header = command("readelf", "-h", p, text=True)
    check("ELF32" in header and re.search(r"Machine:\s+ARM\b", header), rel)
    shutil.copyfile(p, root / rel)
    (root / rel).chmod(0o755 if "/bin/" in rel else 0o644)
    copied[rel] = digest(p)
    for lib in re.findall(r"NEEDED.*?\[(.*?)\]", command("readelf", "-d", p, text=True)):
        check(re.fullmatch(r"[\w.+-]+\.so", lib), "invalid DT_NEEDED")
        path = src / "system/lib" / lib
        if path.is_symlink():
            check(os.readlink(path) == "/apex/com.android.runtime/lib/bionic/" + lib, lib)
            path = runtime / "lib/bionic" / lib
            target = "apex/com.android.runtime/lib/bionic/" + lib
            link = root / "system/lib" / lib
            if not link.is_symlink():
                link.symlink_to("../../" + target)
        else:
            target = "system/lib/" + lib
        pending.append((path, target))
print("Verified Android 11 source and", len(copied), "ELFs", flush=True)
cc, = list(Path("/usr/bin").glob("arm-linux-*-gcc"))
sp.run([cc, "-static", "-Os", "-s", "-Werror", "-Wall", "-Wextra",
        *(["-DEXERCISE_DEADLINE"] if options_in.exercise_deadline else []),
        '-DRUN_TAG="' + tag + '"', "tools/ram11/init.c", "-o", root / "init"], check=True)
check(b"INTERP" not in command("readelf", "-l", root / "init"), "init must be static")
for exe, args, want in (("sh", ["-c", "echo LQ$((6*5))"], b"LQ30"),
                        ("toybox", ["sha256sum", str(root / "sample")], digest(root / "sample").encode())):
    proc = sp.run(["/usr/bin/unshare", "--pid", "--fork", "--mount-proc", "/usr/bin/qemu-arm", "-L", root,
                   root / "system/bin" / exe, *args], capture_output=True, timeout=12, cwd=root,
                  env={"PATH":"/system/bin", "ANDROID_ROOT":"/system", "ANDROID_DATA":"/data",
                       "LD_LIBRARY_PATH":"/system/lib"})
    if proc.returncode or want not in proc.stdout:
        print("Emulation failed", exe, proc.returncode,
              re.findall(rb"[\w+.-]+\.so|SIG[A-Z]+|not found|cannot link|CANNOT LINK EXECUTABLE",
                         proc.stderr)[:12])
        raise RuntimeError("Android binary self-test")
    print("ARM self-test passed", exe, flush=True)
for name in programs:
    deps = command("qemu-arm", "-L", root, "-E", "LD_LIBRARY_PATH=/system/lib",
                   root / "system/bin/linker", "--list", "/system/bin/" + name, stderr=sp.PIPE)
    check(b"libc.so" in deps, "linker closure for " + name)
files = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
check(all(not stat.S_ISBLK((root / p).lstat().st_mode) and not p.endswith((".rc", ".ko"))
          for p in files), "unsafe ramdisk entry")
archive = command("cpio", "-o", "-H", "newc", "--owner=0:0", "--quiet",
                  input=("\n".join(files) + "\n").encode(), cwd=root)
ramdisk = work / ("ramdisk-" + tag + ".gz")
ramdisk.write_bytes(gzip.compress(archive, mtime=0))
check(command("cpio", "-it", "--quiet", input=gzip.decompress(ramdisk.read_bytes())).decode().splitlines()
      == files, "ramdisk round-trip")
unpack = work / ("baseline-" + tag)
pack = ["python3", "-B", "tools/pack_boot.py"]
command(*pack, "unpack", baseline, unpack)
h = json.loads((unpack / "header.json").read_text())
check(h["id_matches_payload"] and h["page_size"] == 2048 and h["kernel_addr"] == 32768
      and h["ramdisk_addr"] == 33554432 and h["tags_addr"] == 31457280, "baseline boot header")
cmd = h["cmdline"]
check(set(t.partition("=")[0] for t in cmd.split()) == {
    "console", "androidboot.hardware", "user_debug", "msm_rtb.filter",
    "ehci-hcd.park", "HDPEDP", "NODLOAD", "mdss_fb.jb43"}, "cmdline allowlist")
check("NODLOAD=1" in cmd and "HDPEDP=1" in cmd, "boot mode")
dt = unpack / "dt.img"
check(digest(dt) == digest(Path("out/jb43-edp-verify/dt.img")), "DT not baseline")
cfg = (out / "kernel.config").read_text()
check(not re.search(r"^CONFIG_(MMC|MMC_.*|MSM_DLOAD_MODE|USB_STORAGE)=[ym]", cfg, re.M), "storage")
check(all("CONFIG_" + s + "=y\n" in cfg for s in (
    "RD_GZIP", "ANDROID_RAM_CONSOLE", "MSM_WATCHDOG_V2", "ANDROID_BINDER_IPC")), "kernel config")
kernel = out / "zImage"
img = out / ("probe-" + tag + ".img")
command(*pack, "pack", "--kernel", kernel, "--ramdisk", ramdisk, "--dt", dt,
        "--cmdline", cmd + " panic=5", "--kernel-addr", "0x8000", "--ramdisk-addr", "0x2000000",
        "--tags-addr", "0x1e00000", "--page-size", "2048", "--out", img)
check(img.stat().st_size <= 16777216, "boot size")
readback = work / ("roundtrip-" + tag)
command(*pack, "unpack", img, readback)
hdr = json.loads((readback / "header.json").read_text())
check(hdr["id_matches_payload"] and hdr["cmdline"] == cmd + " panic=5", "packed boot header")
for n, p in (("kernel.bin", kernel), ("ramdisk.img", ramdisk), ("dt.img", dt)):
    check(digest(readback / n) == digest(p), n)
report = dict(tag=tag, boot=digest(img), baseline=digest(baseline), dt=digest(dt),
              kernel=digest(kernel), config=digest(out / "kernel.config"), ramdisk=digest(ramdisk),
              source=expected["sha256"], contexts=contexts, deadline=options_in.exercise_deadline, elfs=copied, tests=["sh", "toybox"])
(out / ("probe-" + tag + ".json")).write_text(json.dumps(report, indent=2) + "\n")
print("Round-trip verified", img.name, img.stat().st_size)
