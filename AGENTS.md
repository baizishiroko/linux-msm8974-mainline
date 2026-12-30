# Repository Guidelines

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
