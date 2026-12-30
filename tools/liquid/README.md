# LIQUID companion sources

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
