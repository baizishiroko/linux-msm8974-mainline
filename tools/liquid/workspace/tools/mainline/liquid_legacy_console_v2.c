// SPDX-License-Identifier: GPL-2.0-only
/*
 * LIQUID Linux 6.12 physical RAM raw-text console and hardware rescue timer.
 *
 * Writes plaintext into a non-cached circular ring at 0x7fa00000, a 1 MiB
 * region proven to survive reboot into the stock 4.3 kernel untouched.
 * The stock kernel can read it back via /dev/mem mmap after reboot.
 */
#include <linux/console.h>
#include <linux/delay.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/hrtimer.h>
#include <linux/kernel.h>
#include <linux/memremap.h>
#include <linux/of.h>
#include <linux/reboot.h>
#include <linux/string.h>
#include <linux/workqueue.h>
#include <asm/io.h>

#define LQ_BASE        0x7fa00000UL
#define LQ_SIZE        0x100000UL
#define LQ_HDR_SIZE    16
#define LQ_MAGIC       0x4c513644UL  /* "LQ6D" */
#define LQ_DATA_SIZE   (LQ_SIZE - LQ_HDR_SIZE)
#define LQ_WDT_BASE    0xf9017000UL
#define LQ_WDT_RST     0x04
#define LQ_WDT_EN      0x08
#define LQ_WDT_BARK    0x10
#define LQ_WDT_BITE    0x14
#define LQ_IMEM_REASON 0xfe80565cUL

static char __iomem *lq_base;
static DEFINE_RAW_SPINLOCK(lq_lock);
static void __iomem *lq_imem_early;
static void __iomem *lq_wdt_early;

static void lq_ring_write(const char *text, unsigned int count)
{
	unsigned long flags;
	u32 pos, total, i;

	if (!lq_base || !count)
		return;

	raw_spin_lock_irqsave(&lq_lock, flags);
	pos = readl(lq_base + 4);
	total = readl(lq_base + 8);
	if (pos >= LQ_DATA_SIZE)
		pos = 0;

	for (i = 0; i < count; i++) {
		writeb(text[i], lq_base + LQ_HDR_SIZE + pos);
		pos++;
		if (pos >= LQ_DATA_SIZE)
			pos = 0;
	}
	total += count;
	wmb();
	writel(pos, lq_base + 4);
	writel(total, lq_base + 8);
	writel(LQ_MAGIC, lq_base);
	raw_spin_unlock_irqrestore(&lq_lock, flags);
}

static void lq_console_write(struct console *con, const char *text,
			     unsigned int count)
{
	lq_ring_write(text, count);
}

static struct console lq_console = {
	.name = "lqram",
	.write = lq_console_write,
	.flags = CON_PRINTBUFFER | CON_ENABLED | CON_ANYTIME,
	.index = -1,
};

static void __noreturn lq_hw_restart(void)
{
	if (lq_imem_early)
		writel(0x77665500, lq_imem_early + 0x65c);
	if (lq_wdt_early) {
		writel(0, lq_wdt_early + LQ_WDT_EN);
		writel(1, lq_wdt_early + LQ_WDT_RST);
		writel(4096, lq_wdt_early + LQ_WDT_BARK);
		writel(4096, lq_wdt_early + LQ_WDT_BITE);
		writel(1, lq_wdt_early + LQ_WDT_EN);
		wmb();
	}
	mdelay(500);
	mdelay(10000);
	for (;;)
		cpu_relax();
}

static enum hrtimer_restart lq_hard_rescue_timer(struct hrtimer *timer)
{
	/* Runs in hard IRQ context: survives scheduler/workqueue lockup. */
	/* No locking in hard IRQ path (spinlock may be held by interrupted writer). */
	if (lq_imem_early)
		writel(0x77665500, lq_imem_early + 0x65c);
	if (lq_wdt_early) {
		writel(0, lq_wdt_early + LQ_WDT_EN);
		writel(1, lq_wdt_early + LQ_WDT_RST);
		writel(4096, lq_wdt_early + LQ_WDT_BARK);
		writel(4096, lq_wdt_early + LQ_WDT_BITE);
		writel(1, lq_wdt_early + LQ_WDT_EN);
	}
	/* Also enable arch arm_restart (pshold) so kernel_restart path triggers */
	return HRTIMER_NORESTART;
}
static struct hrtimer lq_hard_timer;

static void lq_rescue_work(struct work_struct *work)
{
	static const char msg[] = "\nLIQUID62: rescue deadline reached, restarting to bootloader\n";

	lq_ring_write(msg, sizeof(msg) - 1);
	kernel_restart("bootloader");
	/* If kernel_restart somehow returns (or hangs inside notifier), bite WDT */
	lq_hw_restart();
}
static DECLARE_DELAYED_WORK(lq_rescue, lq_rescue_work);

static void lq_hard_watchdog_init(void)
{
	/* Do NOT pre-arm SoC WDT with unserviced timeout (risk of double-bite reset
	 * into 9008/EDL when kernel panic=5/reboot triggers WDT reset without IMEM magic).
	 * Instead use our hrtimer at 60 s which explicitly writes IMEM bootloader magic
	 * before triggering WDT. */
	lq_imem_early = ioremap(0xfe805000UL, 0x1000);
	lq_wdt_early = ioremap(LQ_WDT_BASE, 0x1000);
	hrtimer_init(&lq_hard_timer, CLOCK_MONOTONIC, HRTIMER_MODE_REL);
	lq_hard_timer.function = lq_hard_rescue_timer;
	hrtimer_start(&lq_hard_timer, ktime_set(60, 0), HRTIMER_MODE_REL);
	wmb();
}

static int __init lq_console_init(void)
{
	static const char banner[] =
		"\n=== LIQUID 6.12 LQ6D RAW CONSOLE ONLINE (WDT 150s, rescue 60s) ===\n";

	if (!of_machine_is_compatible("qcom,msm8974-liquid"))
		return 0;

	lq_base = ioremap(LQ_BASE, LQ_SIZE);
	if (!lq_base)
		return -ENOMEM;

	writel(LQ_MAGIC, lq_base);
	writel(0, lq_base + 4);
	writel(0, lq_base + 8);
	wmb();

	register_console(&lq_console);
	lq_hard_watchdog_init();
	schedule_delayed_work(&lq_rescue, 60 * HZ);

	lq_ring_write(banner, sizeof(banner) - 1);
	pr_notice("LIQUID62: LQ6D raw RAM console ready at 0x7fa00000, rescue armed\n");
	return 0;
}
console_initcall(lq_console_init);
