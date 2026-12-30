// SPDX-License-Identifier: GPL-2.0-only
/* LIQUID RAM diagnostic: preserve the downstream console wire format. */
#include <linux/console.h>
#include <linux/err.h>
#include <linux/init.h>
#include <linux/of.h>
#include <linux/reboot.h>
#include <linux/workqueue.h>
#include "ram_internal.h"

static struct persistent_ram_zone *liquid_console_zone;

static void liquid_console_write(struct console *con, const char *text,
                                 unsigned int count)
{
	persistent_ram_write(liquid_console_zone, text, count);
}

static struct console liquid_console = {
	.name = "lqram",
	.write = liquid_console_write,
	.flags = CON_PRINTBUFFER | CON_ENABLED | CON_ANYTIME,
	.index = -1,
};

static void liquid_deadline(struct work_struct *work)
{
	pr_emerg("LIQUID62: kernel deadline, restarting to bootloader\n");
	kernel_restart("bootloader");
}
static DECLARE_DELAYED_WORK(liquid_rescue, liquid_deadline);

static int __init liquid_console_init(void)
{
	struct persistent_ram_ecc_info ecc = {
		.block_size = 128, .ecc_size = 16, .symsize = 8, .poly = 0x11d,
	};
	struct device_node *node;
	const __be32 *reg;
	int length;

	if (!of_machine_is_compatible("qcom,msm8974-liquid"))
		return 0;
	node = of_find_node_by_path("/reserved-memory/liquid-console@7fa00000");
	if (!node)
		return -ENODEV;
	reg = of_get_property(node, "reg", &length);
	if (!reg || length != 8 || be32_to_cpup(reg) != 0x7fa00000 ||
	    be32_to_cpup(reg + 1) != 0x100000 ||
	    !of_property_read_bool(node, "no-map")) {
		of_node_put(node);
		return -EINVAL;
	}
	of_node_put(node);
	/* Exactly 248 KiB, not ramoops' power-of-two rounded console size. */
	liquid_console_zone = persistent_ram_new(0x7fa00000, 248 * 1024, 0,
						 &ecc, 1, PRZ_FLAG_ZAP_OLD,
						 "liquid-legacy-console");
	if (IS_ERR(liquid_console_zone))
		return PTR_ERR(liquid_console_zone);
	persistent_ram_free_old(liquid_console_zone);
	register_console(&liquid_console);
	schedule_delayed_work(&liquid_rescue, 75 * HZ);
	pr_notice("LIQUID62: legacy console ready, rescue deadline armed\n");
	return 0;
}
subsys_initcall(liquid_console_init);
