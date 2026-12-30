"""Inventory a read-only mounted LIQUID Android 11 image without running its binaries."""
import argparse
import csv
import json
import os
import posixpath
import re
import stat
import struct
import subprocess
import xml.etree.ElementTree as XML
from collections import Counter
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def write_csv(path, columns, rows):
    with path.open("w", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(columns)
        writer.writerows(rows)


def resolve(root, name, apex):
    path = posixpath.normpath("/" + name.lstrip("/"))
    for iteration in range(40):
        current = root
        parts = path.lstrip("/").split("/")
        for index, part in enumerate(parts):
            current = current / part
            if index == 1 and parts[0] == "apex" and part in apex:
                current = root / apex[part]
            if current.is_symlink():
                target = os.readlink(current)
                prefix = "/" + current.parent.relative_to(root).as_posix()
                path = posixpath.normpath(posixpath.join(prefix, target, *parts[index + 1:]))
                break
        else:
            return current
    raise ValueError(f"link loop {name}")


def inspect_policy(root, out):
    vendor = Path("vendor/etc/selinux")
    version = (root / vendor / "plat_sepolicy_vers.txt").read_text().strip()
    require(version == "30.0", version)
    result = {"vendor_version": version}
    for group, directory in (("plat", "system"), ("system_ext", "system/system_ext"),
                             ("product", "system/product")):
        filename = f"{group}_sepolicy_and_mapping.sha256"
        supplied = (root / vendor / ("precompiled_sepolicy." + filename)).read_text().strip()
        actual = (root / directory / "etc/selinux" / filename).read_text().strip()
        result[group + "_mapping_match"] = supplied == actual
    with (root / vendor / "precompiled_sepolicy").open("rb") as stream:
        magic, length = struct.unpack("<II", stream.read(8))
        require(magic == 0xf97cff8c and length < 256, "bad policy header")
        stream.read(length)
        result["precompiled_version"] = struct.unpack("<I", stream.read(4))[0]
    inputs = ["system/etc/selinux/plat_sepolicy.cil", "system/etc/selinux/mapping/30.0.cil",
              "system/system_ext/etc/selinux/system_ext_sepolicy.cil",
              "system/system_ext/etc/selinux/mapping/30.0.cil",
              "vendor/etc/selinux/plat_pub_versioned.cil", "vendor/etc/selinux/vendor_sepolicy.cil"]
    command = ["secilc", "-m", "-M", "true", "-G", "-c", "30", "-o", "/dev/null", "-f", "/dev/null"]
    check = subprocess.run(command + inputs, cwd=root, capture_output=True, text=True)
    (out / "policy.log").write_text(check.stdout + check.stderr)
    result["strict_compile_exit"] = check.returncode
    result["neverallow_diagnostics"] = check.stderr.count("neverallow check failed")
    return result


def inspect_elfs(root, out, files):
    paths = []
    for file in files:
        with file.open("rb") as stream:
            if stream.read(4) == b"\x7fELF":
                paths.append(str(file.relative_to(root)))
    entries = {}
    errors = []
    for index in range(0, len(paths), 96):
        names = paths[index:index + 96]
        # The parser below consumes the English GNU readelf field names even on localized hosts.
        report = subprocess.run(["readelf", "-W", "-h", "-l", "-d", *names],
                                cwd=root, env={**os.environ, "LC_ALL": "C"},
                                capture_output=True, text=True, errors="replace")
        require(report.returncode == 0, f"readelf failed for batch {index}: {report.stderr[:240]}")
        errors.append(report.stderr)
        sections = re.split(r"^File: (.+)$", report.stdout, flags=re.M)
        if len(names) == 1:
            sections = ["", names[0], report.stdout]
        for name, body in zip(sections[1::2], sections[2::2]):
            def field(pattern):
                match = re.search(pattern, body)
                return match[1].strip() if match else ""
            abi = field(r"Class:\s+(\S+)")
            machine = field(r"Machine:\s+(.+)")
            interpreter = field(r"Requesting program interpreter: ([^\]]+)")
            needed = re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", body)
            soname = field(r"\(SONAME\).*?\[([^\]]+)\]")
            entries[name] = (abi, machine, interpreter, needed, soname)
    require(set(paths) == set(entries), "incomplete ELF scan")
    (out / "readelf.log").write_text("".join(errors))
    providers = {(abi, machine, alias) for name, (abi, machine, interp, needed, soname) in entries.items()
                 for alias in (Path(name).name, soname) if alias}
    rows = []
    unresolved = {}
    for name, (abi, machine, interpreter, needed, soname) in entries.items():
        missing = [library for library in needed if (abi, machine, library) not in providers]
        if missing:
            unresolved[name] = missing
        rows.append((name, abi, machine, interpreter, soname, "|".join(needed), "|".join(missing)))
    write_csv(out / "elf.csv", ("path", "class", "machine", "interpreter", "soname", "needed", "unresolved_name"), rows)
    return {"count": len(entries), "architecture": dict(Counter(row[1] + " " + row[2] for row in rows)),
            "missing_by_name": len(unresolved), "vendor_hal_libraries": sum(
                name.startswith("vendor/lib/hw/") for name in paths)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mount", type=Path)
    parser.add_argument("reports", type=Path)
    args = parser.parse_args()
    root = args.mount.resolve()
    out = args.reports.resolve()
    require(out.is_relative_to(Path(__file__).resolve().parent), "output directory")
    options = subprocess.check_output(["findmnt", "-nr", "-o", "OPTIONS", "-M", root], text=True)
    require("ro" in options.strip().split(",") and (root / "system/bin/init").is_file(), "need read-only system mount")
    out.mkdir(exist_ok=False)
    files = []
    links = []
    for directory, subdirs, filenames in os.walk(root):
        for name in sorted(subdirs + filenames):
            path = Path(directory) / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                links.append(path)
            elif stat.S_ISREG(mode):
                files.append(path)
    files.sort()
    result = {"regular_files": len(files), "symlinks": len(links)}
    apex = {}
    for path in files:
        if path.name != "apex_manifest.pb":
            continue
        data = path.read_bytes()
        require(data[0] == 10 and data[1] < 128, f"unexpected manifest {path}")
        name = data[2:2 + data[1]].decode()
        require(name not in apex, name)
        apex[name] = str(path.parent.relative_to(root))
    result["flattened_apex"] = len(apex)
    write_csv(out / "apex.csv", ("name", "directory"), sorted(apex.items()))
    write_csv(out / "symlinks.csv", ("link", "target", "present_with_apex"),
              ((str(link.relative_to(root)), os.readlink(link),
                resolve(root, str(link.relative_to(root)), apex).exists()) for link in sorted(links)))
    for path in ("/init", "/system/bin/bootstrap/linker", "/system/bin/linker", "/system/bin/init",
                 "/system/bin/app_process32", "/system/bin/adbd", "/apex/com.android.adbd/bin/adbd",
                 "/system/bin/dex2oat", "/system/bin/apexd", "/system/bin/servicemanager",
                 "/system/bin/hwservicemanager", "/system/bin/vndservicemanager", "/system/bin/surfaceflinger"):
        target = resolve(root, path, apex)
        result[path] = str(target.relative_to(root)) if target.is_file() and target.stat().st_mode & 0o111 else None
    loaded = {}
    for name in ("system/etc/prop.default", "system/build.prop", "system_ext/build.prop",
                 "vendor/default.prop", "vendor/build.prop", "odm/etc/build.prop", "product/build.prop"):
        prop = resolve(root, name, apex)
        if prop.is_file():
            for line in prop.read_text(errors="replace").splitlines():
                key, equal, value = line.partition("=")
                if equal and not key.startswith("#"):
                    loaded[key.strip()] = value.strip()
    result["static_properties"] = {key: loaded.get(key) for key in (
        "ro.build.version.sdk", "ro.product.cpu.abilist", "ro.product.vendor.device", "ro.zygote",
        "ro.vndk.version", "ro.vndk.lite", "dalvik.vm.isa.arm.variant", "dalvik.vm.isa.arm.features",
        "ro.adb.secure", "ro.secure", "ro.debuggable", "persist.sys.usb.config", "persist.vendor.recovery_update")}
    services = []
    sensitive = []
    paths = []
    for path in files:
        name = str(path.relative_to(root))
        if path.suffix not in (".rc", ".sh") and not path.name.startswith("fstab."):
            continue
        paths.append(name)
        for number, raw in enumerate(path.read_text(errors="replace").splitlines(), 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            words = line.split()
            if words[0] == "service" and len(words) >= 3 and words[2].startswith("/"):
                executable = words[2]
                found = resolve(root, executable, apex).is_file() if "$" not in executable else "dynamic"
                services.append((name, number, words[1], executable, found))
            if re.search(r"/dev/block|/persist\b|/efs\b|flash_recovery|install-recovery|"
                         r"\b(?:applypatch|resize2fs|format|dd|insmod)\b|adb\.tcp\.port|"
                         r"phh-su|sudaemon|rw-system\.sh|reboot (recovery|bootloader)|"
                         r"mount_all|sys\.usb\.config=adb|ro\.zygote|ro\.vndk", line):
                sensitive.append((name, number, line))
    result.update(rc_shell_fstab_files=len(paths), service_definitions=len(services),
                  service_path_absent=sum(row[-1] is False for row in services), review_lines=len(sensitive))
    write_csv(out / "services.csv", ("file", "line", "service", "executable", "found_with_apex"), services)
    write_csv(out / "review.csv", ("file", "line", "directive"), sensitive)
    hals = []
    xml_files = []
    for path in files:
        if "vintf" not in path.parts or path.suffix != ".xml":
            continue
        tree = XML.parse(path).getroot()
        xml_files.append(str(path.relative_to(root)))
        for item in tree.findall("hal"):
            hals.append((str(path.relative_to(root)), tree.tag, tree.get("type"), item.findtext("name"),
                         item.findtext("transport"), "|".join(value.text or "" for value in item.findall("version")),
                         "|".join(value.text or "" for value in item.findall("fqname"))))
    write_csv(out / "vintf.csv", ("file", "document", "type", "name", "transport", "versions", "fqnames"), hals)
    result.update(vintf_documents=len(xml_files), hal_declarations=len(hals))
    result["selinux"] = inspect_policy(root, out)
    result["elf"] = inspect_elfs(root, out, files)
    (out / "android.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
