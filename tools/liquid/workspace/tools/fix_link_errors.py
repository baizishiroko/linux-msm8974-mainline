#!/usr/bin/env python3
"""Repair the remaining unresolved-symbol issues in the 3.4 msm8974 kernel.

Four root causes are addressed:

1. ``net/netfilter/nfnetlink_queue_core.c`` calls ``nfqnl_ct_*``
   unconditionally, but ``nfnetlink_queue_ct.o`` is only linked when
   ``CONFIG_NETFILTER_NETLINK_QUEUE_CT`` is set.  Enabling the option keeps
   the conntrack feature instead of silently dropping it.
2. ``mdss_samsung_tft_video_dual_dsi_panel.c`` calls ``lcd_device_register``,
   which lives behind ``CONFIG_LCD_CLASS_DEVICE``.
3. ``board-8974-gpiomux.c`` provides ``msm_8974_init_gpiomux`` and
   ``wcnss_rf_read_reg`` but no Makefile rule references it.
4. ``poweroff_charging`` is only defined by the Samsung battery driver.
   LIQUID uses bq28400 + smb350, so a small helper derives the same answer
   from ``boot_mode_lpm`` and the ``dc`` power supply state.
"""

from __future__ import annotations

import os
import pathlib
import re


KERNEL = pathlib.Path(os.path.expanduser("~/msm8974-src/kernel"))


def replace_once(path: pathlib.Path, old: str, new: str) -> bool:
    text = path.read_text()
    if new in text:
        print(f"  already applied: {path.relative_to(KERNEL)}")
        return False
    if old not in text:
        raise SystemExit(f"  ERROR: pattern missing in {path.relative_to(KERNEL)}: {old!r}")
    path.write_text(text.replace(old, new, 1))
    print(f"  patched: {path.relative_to(KERNEL)}")
    return True


def set_kconfig(rel: str, symbol: str, value: str) -> None:
    path = KERNEL / rel
    lines = path.read_text().splitlines()
    pattern = re.compile(rf"^(# )?CONFIG_{symbol} is not set$|^CONFIG_{symbol}=")
    replacement = f"CONFIG_{symbol}={value}"
    for index, line in enumerate(lines):
        if pattern.match(line):
            if line == replacement:
                print(f"  already set: {symbol}={value}")
                return
            lines[index] = replacement
            path.write_text("\n".join(lines) + "\n")
            print(f"  set: {symbol}={value}")
            return
    lines.append(replacement)
    path.write_text("\n".join(lines) + "\n")
    print(f"  appended: {symbol}={value}")


HELPER = r'''/* Copyright (c) 2013, The Linux Foundation. All rights reserved.
 *
 * Power-off-charging detection for the Qualcomm LIQUID (MSM8974) board.
 *
 * The Samsung boards answer this question through a global set by
 * sec_battery.c.  LIQUID has no Samsung battery driver: it boots the
 * bq28400 fuel gauge and the smb350 charger instead, so the same question
 * is answered from the kernel boot mode plus the runtime state of the "dc"
 * supply registered by smb350_charger.c.
 *
 * Callers run very early (PIL boot of the modem, OTG charger detection), so
 * a missing or not-yet-probed "dc" supply degrades to "not power-off
 * charging" rather than failing.
 */

#include <linux/kernel.h>
#include <linux/power_supply.h>

extern int boot_mode_lpm;

bool liquid_is_poweroff_charging(void)
{
	static char dc_name[] = "dc";
	struct power_supply *dc;
	union power_supply_propval val;

	if (boot_mode_lpm)
		return true;

	dc = power_supply_get_by_name(dc_name);
	if (!dc || !dc->get_property)
		return false;

	if (dc->get_property(dc, POWER_SUPPLY_PROP_ONLINE, &val) < 0)
		return false;

	return val.intval != 0;
}
'''


def main() -> int:
    print("1/4 nfqueue conntrack + LCD class")
    set_kconfig("arch/arm/configs/msm8974_defconfig", "NETFILTER_NETLINK_QUEUE_CT", "y")
    set_kconfig("arch/arm/configs/msm8974_defconfig", "LCD_CLASS_DEVICE", "y")

    print("2/4 board-8974-gpiomux.o")
    makefile = KERNEL / "arch/arm/mach-msm/Makefile"
    text = makefile.read_text()
    anchor = "obj-$(CONFIG_ARCH_MSM8974) += clock-krait-8974.o board-8974.o"
    if "board-8974-gpiomux.o" not in text:
        if anchor not in text:
            raise SystemExit("  ERROR: MSM8974 Makefile anchor not found")
        makefile.write_text(
            text.replace(
                anchor,
                "obj-$(CONFIG_ARCH_MSM8974) += board-8974-gpiomux.o\n" + anchor,
                1,
            )
        )
        print("  patched: arch/arm/mach-msm/Makefile")
    else:
        print("  already applied: arch/arm/mach-msm/Makefile")

    print("3/4 power-off-charging helper")
    helper = KERNEL / "arch/arm/mach-msm/board-8974-liquid-power.c"
    if helper.read_text() != HELPER if helper.exists() else True:
        helper.write_text(HELPER)
        print(f"  wrote: {helper.relative_to(KERNEL)}")
    else:
        print(f"  already applied: {helper.relative_to(KERNEL)}")

    print("4/4 replace poweroff_charging call sites")
    replace_once(
        KERNEL / "drivers/usb/otg/msm_otg.c",
        "extern int poweroff_charging;",
        "extern bool liquid_is_poweroff_charging(void);",
    )
    replace_once(
        KERNEL / "drivers/usb/otg/msm_otg.c",
        "((readl_relaxed(USB_PORTSC) & PORTSC_LS) == PORTSC_LS) || poweroff_charging",
        "((readl_relaxed(USB_PORTSC) & PORTSC_LS) == PORTSC_LS) ||\n\t    liquid_is_poweroff_charging()",
    )
    replace_once(
        KERNEL / "arch/arm/mach-msm/peripheral-loader.c",
        "extern int poweroff_charging;",
        "extern bool liquid_is_poweroff_charging(void);",
    )
    replace_once(
        KERNEL / "arch/arm/mach-msm/peripheral-loader.c",
        'if ( poweroff_charging && strcmp("mba.mdt",fw_name)==0)',
        'if (liquid_is_poweroff_charging() && strcmp("mba.mdt", fw_name) == 0)',
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
