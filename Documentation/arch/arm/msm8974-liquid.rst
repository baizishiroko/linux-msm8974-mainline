Qualcomm MSM8974 LIQUID bring-up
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
    make O="$build" -j"$(nproc)" zImage         qcom/qcom-msm8974-liquid.dtb         qcom/qcom-msm8974-liquid-bringup.dtb
    python3 -B tools/liquid/workspace/tools/mainline/test_carveouts.py
    python3 -B tools/liquid/workspace/tools/mainline/check_carveouts.py         "$build/arch/arm/boot/dts/qcom/qcom-msm8974-liquid-bringup.dtb"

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
