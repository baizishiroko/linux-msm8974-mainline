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
#include <linux/debugfs.h>
#include <linux/seq_file.h>
#include <linux/fs.h>
#include <linux/uaccess.h>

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


static ssize_t lq_lqr2_read(struct file *filp, char __user *ubuf, size_t count, loff_t *ppos)
{
	u32 total = lqr2_base ? readl(lqr2_base + 8) : 0;
	char *kbuf;
	ssize_t ret = 0;
	size_t chunk, done = 0;

	if (!lqr2_base)
		return -ENODEV;
	if (total > LQR2_BODY)
		total = LQR2_BODY;
	chunk = min_t(size_t, count, 65536);
	kbuf = kmalloc(chunk, GFP_KERNEL);
	if (!kbuf)
		return -ENOMEM;
	while (done < count && *ppos < total) {
		size_t n = min_t(size_t, chunk, total - *ppos);

		memcpy_fromio(kbuf, lqr2_base + LQR2_HDR + *ppos, n);
		if (copy_to_user(ubuf + done, kbuf, n)) {
			ret = done ? (ssize_t)done : -EFAULT;
			break;
		}
		*ppos += n;
		done += n;
	}
	kfree(kbuf);
	return ret;
}


static ssize_t lql_lqlog_read(struct file *filp, char __user *ubuf, size_t count, loff_t *ppos)
{
	void __iomem *base = ioremap(0x7e800000UL, 0x100000 + 4096);
	u32 total;
	char *kbuf;
	size_t done = 0, chunk;

	if (!base)
		return -ENOMEM;
	total = readl(base + 8);
	if (total > 0x100000) {
		iounmap(base);
		return -EIO;
	}
	while (done < count && *ppos < total) {
		chunk = min_t(size_t, count - done, 65536);
		if (chunk > total - *ppos)
			chunk = total - *ppos;
		kbuf = kmalloc(chunk, GFP_KERNEL);
		if (!kbuf) {
			iounmap(base);
			return done ? (ssize_t)done : -ENOMEM;
		}
		memcpy_fromio(kbuf, base + 4096 + *ppos, chunk);
		if (copy_to_user(ubuf + done, kbuf, chunk)) {
			kfree(kbuf);
			iounmap(base);
			return done ? (ssize_t)done : -EFAULT;
		}
		kfree(kbuf);
		*ppos += chunk;
		done += chunk;
	}
	iounmap(base);
	return (ssize_t)done;
}

static const struct file_operations lq_lqlog_fops = {
	.owner = THIS_MODULE,
	.read = lql_lqlog_read,
	.llseek = default_llseek,
};

static const struct file_operations lq_lqr2_fops = {
	.owner = THIS_MODULE,
	.read = lq_lqr2_read,
	.llseek = default_llseek,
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

static int __init lqr_debugfs_init(void)
{
	if (!of_machine_is_compatible("qcom,msm8974-liquid-bringup"))
		return 0;
	debugfs_create_file("lq_lqr2", 0444, NULL, NULL, &lq_lqr2_fops);
	debugfs_create_file("lq_lqlog", 0444, NULL, NULL, &lq_lqlog_fops);
	return 0;
}
late_initcall(lqr_debugfs_init);
