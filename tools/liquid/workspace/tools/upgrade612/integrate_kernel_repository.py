#!/usr/bin/env python3
"""Move the tested LIQUID overlays into the active kernel repository."""
from pathlib import Path
import re

PROJECT = Path("/mnt/g/msm8974")
SOURCE = Path("/root/liquid-mainline/linux")
TOOLS = PROJECT / "tools/upgrade612"
MACHINE = 'of_machine_is_compatible("qcom,msm8974-liquid-bringup")'


def write(relative: str, text: str) -> None:
    destination = SOURCE / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text)


def dependency(relative: str, symbol: str) -> None:
    path = SOURCE / relative
    text = path.read_text()
    start = text.index(f"config {symbol}\n")
    end = text.find("\nconfig ", start + 1)
    if end < 0:
        end = len(text)
    block = text[start:end]
    if "\tselect PM_OPP\n" not in block:
        offset = block.index("\n\tselect ")
        block = block[:offset] + "\n\tselect PM_OPP" + block[offset:]
    path.write_text(text[:start] + block + text[end:])


dependency("drivers/mmc/host/Kconfig", "MMC_SDHCI_MSM")
dependency("drivers/pmdomain/qcom/Kconfig", "QCOM_RPMPD")

base = SOURCE / "arch/arm/boot/dts/qcom/qcom-msm8974-liquid.dts"
base.write_text(base.read_text().replace(
    "Qualcomm MSM8974 LIQUID (storage-isolated port)", "Qualcomm MSM8974 LIQUID"))
dt = (TOOLS / "liquid-612-v3.dts").read_text()
dt = re.sub(r'\tmodel = .*?;\n',
            '\tmodel = "Qualcomm MSM8974 LIQUID (experimental bring-up)";\n'
            '\tcompatible = "qcom,msm8974-liquid-bringup",\n'
            '\t\t     "qcom,msm8974-liquid", "qcom,msm8974";\n', dt, count=1)
dt = re.sub(r'^\s*bootargs = .*;\n', '', dt, flags=re.M)
dt = dt.replace('reg = <0x7e100000 0x00200000>;', 'reg = <0x7e100000 0x00100000>;')
dt = dt.replace('&reserved_memory {', '&reserved_memory {\n'
                '\tlqusb_trace@7e280000 {\n'
                '\t\treg = <0x7e280000 0x00001000>;\n\t\tno-map;\n\t};')
dt = dt.replace('    status = "disabled";', '\tstatus = "disabled";')
dt = dt.replace('sdc1_on_v3', 'sdc1_default').replace('sdc1-on-v3', 'sdc1-default')
dt = dt.replace('sdc1_off_v3', 'sdc1_sleep').replace('sdc1-off-v3', 'sdc1-sleep')
write("arch/arm/boot/dts/qcom/qcom-msm8974-liquid-bringup.dts", dt)
makefile = SOURCE / "arch/arm/boot/dts/qcom/Makefile"
text = makefile.read_text()
anchor = '\tqcom-msm8974-liquid.dtb \\\n'
assert text.count(anchor) == 1
makefile.write_text(text.replace(anchor,
    anchor + '\tqcom-msm8974-liquid-bringup.dtb \\\n'))

ram = (TOOLS / "liquid_v3_lqram.c").read_text()
ram = ram.replace('#include <linux/string.h>',
                  '#include <linux/string.h>\n#include <linux/of.h>')
ram = ram.replace('first 8 MiB kept', 'first 4 MiB kept')
ram = ram.replace('static int __init lqr_init(void)\n{',
                  'static int __init lqr_init(void)\n{\n'
                  f'\tif (!{MACHINE})\n\t\treturn 0;\n')
write("arch/arm/mach-qcom/liquid-ram-console.c", ram)

rescue = (TOOLS / "liquid_v3_rescue.c").read_text()
rescue = rescue.replace('RAM/p12 kmsg dump', 'reserved-RAM kmsg capture')
for header in ('slab', 'vmalloc', 'blkdev'):
    if header != 'slab':
        rescue = rescue.replace(f'#include <linux/{header}.h>\n', '')
rescue = rescue.replace('#include <linux/path.h>',
                        '#include <linux/path.h>\n#include <linux/soc/qcom/msm8974-liquid.h>')
rescue = re.sub(r'/\* p12 is 3 GiB;.*?#define DUMP_MAX_BYTES[^\n]*\n\n',
                '', rescue, flags=re.S)
rescue = re.sub(r'^static (?:atomic_t kmsg_len.*|char \*kbuf;|struct kmsg_dump_iter p12_iter.*|'
                r'struct file \*bfile;|loff_t bpos.*|DEFINE_MUTEX\(p12_lock\);|'
                r'bool enable_p12_dump;)\n', '', rescue, flags=re.M)
rescue = rescue.replace('module_param(enable_p12_dump, bool, 0644);\n', '')
rescue = rescue.replace('void liquid_msm8974_usb_log_status(void);\n', '')
start = rescue.index('static int write_raw_chunk(')
end = rescue.index('static void __noreturn hard_reset_hw', start)
rescue = rescue[:start] + rescue[end:]
rescue = rescue.replace('\t\tflush_kmsg_safe();\n', '').replace('\tflush_kmsg_safe();\n', '')
start = rescue.index('static struct file *open_p12_write(')
end = rescue.index('static struct kobject *lq_kobj;', start)
rescue = rescue[:start] + rescue[end:]
rescue = rescue.replace('int ticks = 0, open_tries = 0;', 'int ticks = 0;')
start = rescue.index('\t\tif (enable_p12_dump')
end = rescue.index('\t\tif (rescue_seconds > 0 &&', start)
rescue = rescue[:start] + rescue[end:]
rescue = rescue.replace('\timem_va = ioremap(IMEM_PHYS, 0x1000);',
    f'\tif (!{MACHINE})\n\t\treturn 0;\n\n'
    '\timem_va = ioremap(IMEM_PHYS, 0x1000);')
rescue = re.sub(r'\tkbuf = vmalloc\(DUMP_MAX_BYTES\);\n\tif \(!kbuf\)\n'
                r'\t\treturn -ENOMEM;\n\tmemset\(kbuf, 0, 4096\);\n', '', rescue)
rescue = rescue.replace('static int __init rescue_late_init(void)\n{',
    'static int __init rescue_late_init(void)\n{\n'
    f'\tif (!{MACHINE})\n\t\treturn 0;\n')
assert not any(word in rescue for word in ('p12', 'bfile', 'kbuf', 'DUMP_MAX', 'kernel_write('))
write("arch/arm/mach-qcom/liquid-rescue.c", rescue)

usb = (TOOLS / "liquid_v4_usb.c").read_text()
usb = usb.replace('#include <linux/regulator/consumer.h>',
                  '#include <linux/regulator/consumer.h>\n'
                  '#include <linux/soc/qcom/msm8974-liquid.h>')
usb = usb.replace('void liquid_msm8974_usb_phy_init(void);\n\n', '')
usb = usb.replace('void liquid_msm8974_usb_log_status(void);\n\n', '')
usb = usb.replace('\ttr_va = ioremap(TRACE_PHYS, 0x1000);',
    f'\tif (!{MACHINE})\n\t\treturn 0;\n\n'
    '\ttr_va = ioremap(TRACE_PHYS, 0x1000);')
usb = usb.replace('void liquid_msm8974_usb_phy_init(void)\n{\n\tint ret;',
    'void liquid_msm8974_usb_phy_init(void)\n{\n\tint ret;\n\n'
    f'\tif (!{MACHINE})\n\t\treturn;')
write("arch/arm/mach-qcom/liquid-usb.c", usb)

header = '''/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef __LINUX_SOC_QCOM_MSM8974_LIQUID_H
#define __LINUX_SOC_QCOM_MSM8974_LIQUID_H

#include <linux/kconfig.h>

#if IS_ENABLED(CONFIG_MSM8974_LIQUID_BRINGUP)
void liquid_msm8974_usb_phy_init(void);
void liquid_msm8974_usb_log_status(void);
#else
static inline void liquid_msm8974_usb_phy_init(void) { }
static inline void liquid_msm8974_usb_log_status(void) { }
#endif

#endif /* __LINUX_SOC_QCOM_MSM8974_LIQUID_H */
'''
write("include/linux/soc/qcom/msm8974-liquid.h", header)

path = SOURCE / "arch/arm/mach-qcom/Kconfig"
text = path.read_text()
entry = '''config MSM8974_LIQUID_BRINGUP
\tbool "Experimental MSM8974 LIQUID hardware diagnostics"
\tdepends on USB_DWC3_QCOM=y && SPMI=y
\tdepends on DEBUG_FS && WATCHDOG
\thelp
\t  Enable the board-specific USB PHY sequence, reserved-RAM console,
\t  and timed watchdog recovery used during LIQUID development.
\t  These helpers run only with qcom-msm8974-liquid-bringup.dtb.
\t  They access fixed register addresses and reset to the bootloader
\t  after 120 seconds unless explicitly disabled through sysfs.
\t  No raw block-device logging is included. Say N for normal kernels.

'''
assert 'config MSM8974_LIQUID_BRINGUP' not in text
path.write_text(text.replace('\nendif', '\n' + entry + 'endif'))
path = SOURCE / "arch/arm/mach-qcom/Makefile"
path.write_text(path.read_text() +
    'obj-$(CONFIG_MSM8974_LIQUID_BRINGUP) += liquid-ram-console.o liquid-rescue.o liquid-usb.o\n')

path = SOURCE / "drivers/usb/dwc3/dwc3-qcom.c"
text = path.read_text().replace('#include "core.h"',
    '#include <linux/soc/qcom/msm8974-liquid.h>\n#include "core.h"')
anchor = '\tret = dwc3_qcom_of_register_core(pdev);'
assert text.count(anchor) == 1
text = text.replace(anchor,
    '\tif (of_machine_is_compatible("qcom,msm8974-liquid-bringup"))\n'
    '\t\tliquid_msm8974_usb_phy_init();\n\n' + anchor)
path.write_text(text)
print('NATIVE_KERNEL_SOURCES_INTEGRATED')
