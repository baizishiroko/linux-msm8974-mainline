// SPDX-License-Identifier: GPL-2.0
/* LIQUID persistent RAM console logger (survives warm reset outside /memory).
 * Writes directly in console->write (synchronous on non-RT) AND maintains a raw
 * append-only mirror at 0x7e400000 (no wrap, first 4 MiB kept) to preserve early boot
 * output independently of ring overwrite or kmsg_dump iteration.
 */
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/console.h>
#include <linux/string.h>
#include <linux/of.h>

#define LQR_PHYS       0x7e100000UL
#define LQR_SIZE       (1 * 1024 * 1024)
#define LQR_HDR        4096
#define LQR_BODY       (LQR_SIZE - LQR_HDR)

#define LQR2_PHYS      0x7e400000UL
#define LQR2_SIZE      (4 * 1024 * 1024)
#define LQR2_HDR       4096
#define LQR2_BODY      (LQR2_SIZE - LQR2_HDR)

static void __iomem *lqr_base;
static void __iomem *lqr2_base;
static unsigned int lqr_pos;
static unsigned int lqr2_pos;

static void lqr_write(struct console *con, const char *s, unsigned int count)
{
	unsigned int off, chunk;
	const char *p = s;
	unsigned int n = count;

	if (!lqr_base)
		return;
	while (n > 0) {
		off = lqr_pos % LQR_BODY;
		chunk = min_t(unsigned int, n, LQR_BODY - off);
		memcpy_toio(lqr_base + LQR_HDR + off, p, chunk);
		lqr_pos += chunk;
		p += chunk;
		n -= chunk;
	}
	if (lqr2_base && lqr2_pos < LQR2_BODY) {
		unsigned int w = min_t(unsigned int, count, LQR2_BODY - lqr2_pos);
		memcpy_toio(lqr2_base + LQR2_HDR + lqr2_pos, s, w);
		lqr2_pos += w;
		memcpy_toio(lqr2_base, "LQR20002", 8);
		writel(lqr2_pos, lqr2_base + 8);
		writel(0, lqr2_base + 12);
	}
	/* Header: magic "LQRM0001", total bytes written, wrapped flag */
	memcpy_toio(lqr_base, "LQRM0001", 8);
	writel(lqr_pos, lqr_base + 8);
	writel(lqr_pos >= LQR_BODY ? 1 : 0, lqr_base + 12);
	wmb();
}

static struct console lqr_console = {
	.name = "lqram",
	.write = lqr_write,
	.flags = CON_PRINTBUFFER | CON_ANYTIME,
	.index = -1,
};

static int __init lqr_init(void)
{
	if (!of_machine_is_compatible("qcom,msm8974-liquid-bringup"))
		return 0;

	lqr_base = ioremap(LQR_PHYS, LQR_SIZE);
	if (!lqr_base)
		return -ENOMEM;
	lqr2_base = ioremap(LQR2_PHYS, LQR2_SIZE);
	/* lqr (ring) starts fresh; lqr2 is a persistent flight recorder that
	 * APPENDS across warm resets so bootloop logs survive into rescue.
	 */
	lqr_pos = 0;
	if (lqr2_base) {
		if (memcmp(lqr2_base, "LQR20002", 8) ||
		    readl(lqr2_base + 8) >= LQR2_BODY) {
			memset_io(lqr2_base, 0, LQR2_HDR);
			lqr2_pos = 0;
			memcpy_toio(lqr2_base, "LQR20002", 8);
			writel(0, lqr2_base + 8);
		} else {
			lqr2_pos = readl(lqr2_base + 8);
		}
		if (lqr2_pos < LQR2_BODY - 128) {
			const char sep[] = "\n=== LQ BOOT BOUNDARY ===\n";
			memcpy_toio(lqr2_base + LQR2_HDR + lqr2_pos, sep, sizeof(sep) - 1);
			lqr2_pos += sizeof(sep) - 1;
			writel(lqr2_pos, lqr2_base + 8);
		}
		wmb();
	}
	register_console(&lqr_console);
	return 0;
}
console_initcall(lqr_init);
