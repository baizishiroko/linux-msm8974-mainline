#!/usr/bin/env python3
"""Export project sources, never device data, into the native kernel tree."""
import os
from pathlib import Path
import ast
import json
import re

PROJECT = Path("/mnt/g/msm8974")
KERNEL = Path("/root/liquid-mainline/linux")
DEST = KERNEL / "tools/liquid/workspace"
EXTENSIONS = {
    ".py", ".sh", ".ps1", ".c", ".h", ".cs", ".go", ".patch",
    ".dts", ".mk", ".prop", ".dependencies", ".inf",
}
WHITESPACE_CLEANUP = {
    "kernel-patches/arch-msm-Kconfig", "kernel-patches/qpnp-charger.c",
    "kernel-patches/radio-iris.c", "kernel-patches/vmscan.c",
    "kernel-patches/wcnss_wlan.c", "tools/upgrade612/dis_adbd_cs.py",
}


def add_os_import(text):
    tree = ast.parse(text)
    if any(isinstance(n, ast.Import) and any(a.name == "os" for a in n.names)
           for n in tree.body):
        return text
    line = 0
    for node in tree.body:
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)) or (
                isinstance(node, ast.ImportFrom) and node.module == "__future__"):
            line = node.end_lineno
        else:
            break
    lines = text.splitlines(keepends=True)
    lines.insert(line, "import os\n")
    return "".join(lines)


def public_python(text, relative):
    if "IGNORED_SERIALS =" in text:
        text = re.sub(r"^IGNORED_SERIALS = .*",
                      'IGNORED_SERIALS = set(filter(None, os.environ.get('
                      '"LIQUID_IGNORED_SERIALS", "").split(",")))',
                      text, flags=re.M)
        text = add_os_import(text)
    if relative == "tools/upgrade612/bind_adb_driver.py":
        text = re.sub(r"(?m)^(\s*)target_sub = .*",
                      r'\1target_sub = os.environ["LIQUID_USB_INSTANCE"].upper()', text)
        text = add_os_import(text)
    if relative == "tools/upgrade612/usb_port_reset.py":
        text = re.sub(r"(?m)^(\s*)inst = r[\"'].*",
                      r'\1inst = os.environ["LIQUID_USB_INSTANCE"]', text)
        text = add_os_import(text)
    ast.parse(text, filename=relative)
    return text


def main():
    candidates = []
    for directory in ("tools", "device", "kernel-patches"):
        for path in (PROJECT / directory).rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if "codex_draft" in path.parts:
                continue
            if (path.suffix.lower() in EXTENSIONS or directory == "kernel-patches"
                    or path.name in ("fstab.qcom", "board-info.txt")):
                candidates.append(path)
    candidates.extend((PROJECT / "audit").glob("*.py"))
    candidates.extend((PROJECT / "docs/tools").glob("*.py"))

    private_serials = set()
    for name in ("test_v4_run.py", "test_v5_run.py"):
        tree = ast.parse((PROJECT / "tools/upgrade612" / name).read_text())
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "IGNORED_SERIALS"
                    for t in node.targets):
                private_serials.update(ast.literal_eval(node.value))

    secret = re.compile(
        r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
        r"sk-[A-Za-z0-9_-]{25,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
    entries = []
    for source in sorted(set(candidates)):
        relative = source.relative_to(PROJECT).as_posix()
        text = source.read_text(encoding="utf-8-sig")
        if source.suffix == ".py":
            text = public_python(text, relative)
        if relative in WHITESPACE_CLEANUP:
            cleaned = []
            for line in text.splitlines():
                line = line.rstrip()
                if source.suffix == ".py":
                    cleaned.append(line)
                    continue
                prefix = re.match(r"[ \t]*", line).group()
                width = len(prefix.expandtabs(8))
                cleaned.append("\t" * (width // 8) + " " * (width % 8) + line[len(prefix):])
            text = "\n".join(cleaned).rstrip() + "\n"
        for serial in private_serials:
            text = text.replace(serial, "DEVICE_SERIAL_REQUIRED")
        # A volume GUID identifies the author's disk; retain an invalid template.
        text = re.sub(r"(?i)Volume\{[0-9a-f-]{36}\}",
                      "Volume{LIQUID_VOLUME_GUID_REQUIRED}", text)
        if secret.search(text):
            raise ValueError("Credential-shaped literal in " + relative)
        target = DEST / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        if source.suffix == ".sh" or text.startswith("#!/"):
            target.chmod(0o755)
        entries.append(relative)
    manifest = {
        "scope": "Project source snapshot; native kernel changes live in their normal paths",
        "files": entries,
        "excluded": ["images and backups", "vendor binaries", "raw device logs",
                     "generated audit data", "scratch files and caches",
                     "unrelated codex_draft helpers"],
        "public_configuration": {
            "LIQUID_IGNORED_SERIALS": "Comma-separated unrelated device IDs to exclude",
            "LIQUID_USB_INSTANCE": "Explicit Windows USB instance for driver operations",
        },
    }
    (DEST.parent / "source-inventory.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("PUBLIC_PROJECT_SOURCES", len(entries))


if __name__ == "__main__":
    main()
