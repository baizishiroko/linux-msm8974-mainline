#!/usr/bin/env python3
"""Document and tidy the repository-native LIQUID port for publication."""
from pathlib import Path
import re

ROOT = Path("/root/liquid-mainline/linux")


def write(name, text):
    path = ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


for name in ("liquid-ram-console.c", "liquid-rescue.c", "liquid-usb.c"):
    path = ROOT / "arch/arm/mach-qcom" / name
    text = path.read_text()
    lines = []
    for line in text.splitlines(keepends=True):
        prefix = re.match(r"[ \t]*", line).group()
        width = len(prefix.expandtabs(8))
        lines.append("\t" * (width // 8) + " " * (width % 8) + line[len(prefix):])
    text = "".join(lines).replace("static int lq_off = 0;", "static int lq_off;")
    if name == "liquid-rescue.c":
        text = text.replace("#include <linux/path.h>\n", "")
        first = text.index("#include <linux/fs.h>\n")
        offset = first + len("#include <linux/fs.h>\n")
        text = text[:offset] + text[offset:].replace("#include <linux/fs.h>\n", "")
    if name == "liquid-ram-console.c":
        text = text.replace("so panic/hang tail\n * is never lost to ring overwrite or kmsg_dump iter quirks.",
                            "to preserve early boot\n * output independently of ring overwrite or kmsg_dump iteration.")
        text = text.replace("/* Keep prior buffer if magic matches (for debugging consecutive boots is off by default). */",
                            "/* Start a new capture; collect the old buffers before booting again. */")
    path.write_text(text)

write("Documentation/arch/arm/msm8974-liquid.rst", '''Qualcomm MSM8974 LIQUID bring-up
=================================

This branch adds an experimental LIQUID tablet port to the Linux 6.12.0
baseline at commit 432e2be01cde748af2e0b1c2288964655cfae005, from the
``qcom-msm8974-6.12.y`` development line. It is not a completed Android
device release or an update to the latest 6.12.y stable revision.

Source layout
-------------

* ``qcom-msm8974-liquid.dts`` describes the base board and preserves the
  stock firmware carveouts. Display, touch and storage remain disabled
  in this base description. RAM geometry comes from bootloader fixups.
* ``qcom-msm8974-liquid-bringup.dts`` adds the tested eMMC supplies and
  pin configuration, the USB wrapper and reserved diagnostic RAM. The
  BLSP2 DMA controller remains disabled after a reproducible probe hang.
* ``CONFIG_MSM8974_LIQUID_BRINGUP`` is disabled by default. Its fixed-MMIO
  diagnostics only run with ``qcom,msm8974-liquid-bringup``. The USB PHY
  hook runs after the QCOM parent reset and before DWC3 core registration.
* RPM power domains and Qualcomm SDHCI select PM_OPP independently of
  CPU_FREQ, avoiding unsupported OPP operations when CPU_FREQ is off.
* ``tools/liquid/workspace`` preserves the companion Android device
  configuration, legacy patches, image tools and diagnostic source.

Build and check
---------------

Use an ARM32 GCC cross compiler, Python 3, make, and device-tree-compiler
(``dtc`` and ``fdtget``). From the kernel root::

    export ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-
    build=../build-liquid
    make O="$build" liquid_bringup_defconfig
    make O="$build" -j"$(nproc)" zImage \
        qcom/qcom-msm8974-liquid.dtb \
        qcom/qcom-msm8974-liquid-bringup.dtb
    python3 -B tools/liquid/workspace/tools/mainline/test_carveouts.py
    python3 -B tools/liquid/workspace/tools/mainline/check_carveouts.py \
        "$build/arch/arm/boot/dts/qcom/qcom-msm8974-liquid-bringup.dtb"

The defconfig and DT do not embed a command line or a local initramfs.
A bootable Android image also requires a matching legacy boot header,
QCDT selection, bootloader memory fixups, ramdisk and user-supplied system
and vendor inputs. The archived boot packers document that workflow;
their original machine paths require adaptation. Kernel compilation
alone does not produce or validate those Android inputs.

Diagnostic behavior
-------------------

The bring-up configuration arms a watchdog and requests a warm return to
the bootloader after 120 seconds. On a responsive diagnostic kernel,
writing ``0`` to ``/sys/kernel/lqrescue/rescue_seconds`` disables the timed
recovery. Early hardware lockups can still require manual recovery.
Capture RAM before another diagnostic boot, which clears its headers.
The native helpers perform no raw block-device log writes.

Reserved RAM uses these non-overlapping regions::

    0x7e100000 + 1 MiB   LQRM0001 console ring
    0x7e280000 + 4 KiB   USB initialization trace
    0x7e400000 + 4 MiB   LQR20002 append-only early console capture
    0x7e800000 + 2 MiB   LQKMSG61 rescue capture reservation

Console and rescue headers occupy 4096 bytes; a little-endian length is
stored at offset 8. LQRM0001 also stores its wrap flag at offset 12.
The append-only capture retains the beginning of the boot, not the tail
after filling. Rescue content currently has a 1 MiB software limit.

Validation and remaining work
-----------------------------

The equivalent v5h overlay build ran on LIQUID for approximately 123
seconds, recognized eMMC, mounted the Android 12 system and entered real
Android init first and second stages. The 120-second return and rescue
RAM log collection worked. No kernel panic was observed in that run.
These tests used permissive diagnostics; enforcing SELinux is unverified.

USB PHY register operations and gadget endpoint setup completed, but
the host did not enumerate CDC and received zero serial bytes. Display,
touch, graphics services and complete Android boot remain unfinished.
The repository-native integration has compiled successfully; it has not
yet been booted on hardware. Earlier overlay results must not be reported
as physical verification of this exact native build.
''')

index = ROOT / "Documentation/arch/arm/index.rst"
if index.exists():
    text = index.read_text()
    suffix = "\n.. toctree::\n   :maxdepth: 1\n\n   msm8974-liquid\n"
    if text.endswith(suffix):
        text = text[:-len(suffix)]
    if "   msm8974-liquid\n" not in text and "   netwinder\n" in text:
        text = text.replace("   netwinder\n", "   msm8974-liquid\n\n   netwinder\n", 1)
    if "   msm8974-liquid\n" not in text:
        anchor = "   :maxdepth: 2\n"
        if anchor in text:
            text = text.replace(anchor, anchor + "\n   msm8974-liquid\n", 1)
        else:
            text += "\n.. toctree::\n   :maxdepth: 1\n\n   msm8974-liquid\n"
    index.write_text(text)

write("tools/liquid/.gitignore", '''# Keep the project patch sources despite the kernel-wide *.patch rule.
!workspace/**/*.patch

__pycache__/
*.py[cod]
*.img
*.raw
*.dtb
*.so
workspace/out/
workspace/logs/
workspace/vendor/
''')
write("tools/liquid/.gitattributes", '''# Patch context lines must retain their original whitespace.
workspace/**/*.patch -whitespace
''')

write("tools/liquid/README.md", '''# LIQUID companion sources

The kernel port is built from its normal `arch/`, `drivers/`, and `include/`
paths. Follow [the bring-up guide](../../Documentation/arch/arm/msm8974-liquid.rst)
for the repository-native build.

`workspace/` is the source snapshot of the companion project, preserving
relative imports and directory layout. `source-inventory.json` lists every
included source file and the excluded artifact categories.

- `device/qcom/msm8974-liquid/`: Android product, property and fstab sources,
  with the historical decompiled board reference.
- `kernel-patches/`: legacy 3.4 development sources and patches; these are
  separate from the native 6.12 port.
- `tools/upgrade612/`: image preparation, vendor boot-file fixes, reserved-RAM
  readers, USB helpers and physical test runners, including the v5h sources.
- `tools/mainline/`, `tools/a12/`, `tools/ram11/`: earlier build, packing, QEMU
  and validation tools. `audit/*.py` contains audit programs, without reports.

The historical wrappers retain original workspace/toolchain paths and local
image dependencies. Review their arguments and adapt paths before execution.
`integrate_kernel_repository.py` is a one-time, non-idempotent migration
record; the changes are already present in this kernel. Do not rerun it here.
The archived overlay builders are retained for provenance; native builds
use `liquid_bringup_defconfig` and the kernel Makefile.

Android image generation requires independently supplied system/vendor
images and prepared policy files. Its debugging settings and permissive
tests do not establish enforcing compatibility or complete Android boot.
No image, proprietary binary, backup, raw device log or credential is
included. Device-specific exclusion lists use `LIQUID_IGNORED_SERIALS`;
Windows driver operations require `LIQUID_USB_INSTANCE`. Private disk GUIDs
are replaced with invalid templates that require explicit configuration.

The snapshot includes historical raw-device tools. They are never invoked
by a normal kernel build. Verify the target and partition layout before
running a physical test or write operation. Syntax validation of the source
snapshot does not imply every historical workflow was rerun.
''')

if not (ROOT / "AGENTS.md").exists():
    write("AGENTS.md", '''# Repository Guidelines

## Project Structure & Module Organization

This Linux 6.12 tree contains the experimental ARMv7 MSM8974 LIQUID port.
Board descriptions live in `arch/arm/boot/dts/qcom/`; diagnostic helpers
live in `arch/arm/mach-qcom/`. Shared driver changes belong in `drivers/`
and their declarations in `include/linux/`. The bring-up configuration is
`arch/arm/configs/liquid_bringup_defconfig`. See
`Documentation/arch/arm/msm8974-liquid.rst` for hardware status. Companion
Android and historical development sources are in `tools/liquid/workspace/`.

## Build, Test, and Development Commands

Use a separate output directory and an ARM32 GCC cross compiler:

```sh
export ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-
make O=../build-liquid liquid_bringup_defconfig
make O=../build-liquid -j8 zImage qcom/qcom-msm8974-liquid-bringup.dtb
python3 -B tools/liquid/workspace/tools/mainline/test_carveouts.py
git diff --check
```

These configure/build the diagnostic kernel, exercise compiled DTB
reservation checks using Python unittest and dtc, and check whitespace.

## Coding Style & Naming Conventions

Follow kernel style: tabs for C/DTS indentation, subsystem naming and
SPDX headers. Use four spaces and snake_case for Python. Run
`scripts/checkpatch.pl` on native kernel changes and explain remaining
diagnostics. Keep board-only register handling behind
`CONFIG_MSM8974_LIQUID_BRINGUP` and the dedicated bring-up compatible.

## Testing Guidelines

Build affected objects and both LIQUID DTBs. Check firmware reservations
with `check_carveouts.py`; verify configuration-disabled builds for shared
hooks. Tests use `test_*.py`; no project-wide coverage threshold is set.
Distinguish compilation, QEMU execution, partial physical init and complete
Android boot. Record unverified stages and keep original evidence local.

## Commit & Pull Request Guidelines

Use subsystem-prefixed imperative subjects, matching history: for example,
`ARM: dts: qcom: Add MSM8974 LIQUID bring-up description`. Explain the
failure, resulting behavior, validation and remaining hardware limitations.
Link issues when applicable; include screenshots for verified display work.

## Device Configuration

The diagnostic kernel defaults to a 120-second recovery timer. Preserve
reserved RAM boundaries and verify the specific LIQUID before device
operations. Publish source and sanitized findings; keep credentials,
hardware identifiers, raw logs, backups and firmware images local.
''')
print("NATIVE_PUBLICATION_DOCUMENTED")
