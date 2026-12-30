// SPDX-License-Identifier: GPL-2.0
/* LIQUID 6.12 rescue: early HW watchdog -> warm-reset fastboot, RAM/p12 kmsg dump. */
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/delay.h>
#include <linux/reboot.h>
#include <linux/notifier.h>
#include <linux/panic_notifier.h>
#include <linux/kthread.h>
#include <linux/sched.h>
#include <linux/slab.h>
#include <linux/vmalloc.h>
#include <linux/blkdev.h>
#include <linux/fs.h>
#include <linux/moduleparam.h>
#include <linux/jiffies.h>
#include <linux/mutex.h>
#include <linux/kmsg_dump.h>
#include <linux/sysfs.h>
#include <linux/kobject.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/syscalls.h>
#include <linux/fs.h>
#include <linux/path.h>

#define IMEM_PHYS         0xfe805000UL
#define IMEM_DLOAD0       0x00
#define IMEM_DLOAD1       0x04
#define IMEM_REASON       0x65c
#define IMEM_EMERG        0xfe0
#define IMEM_CAUSE        0x66c
#define REASON_FASTBOOT   0x77665500U
#define REASON_NORMAL     0x12345678U

#define PSHOLD_PHYS       0xfc4ab000UL
#define SPMI_BASE         0xfc4cf000UL
#define KPSS_WDT_PHYS     0xf9017000UL
#define WDT_TICK_HZ       32768U

/* p12 is 3 GiB; keep the complete dump within its final 2 MiB. */
#define DUMP_BYTE_OFF     0xBFE00000LL
#define DUMP_MAX_BYTES    (2 * 1024 * 1024)

/* Warm-reset preserved RAM log mirror written by rescue (separate from lqram console). */
#define LQLOG_PHYS        0x7e800000UL
#define LQLOG_MAX         (1 * 1024 * 1024)

static void __iomem *imem_va;
static void __iomem *pshold_va;
static void __iomem *spmi_va;
static void __iomem *wdt_va;
static void __iomem *lqlog_va;

static atomic_t dying = ATOMIC_INIT(0);
static atomic_t kmsg_len = ATOMIC_INIT(0);
static char *kbuf;
static struct kmsg_dump_iter p12_iter = { .cur_seq = 0, .next_seq = U64_MAX };
static struct kmsg_dump_iter lql_iter = { .cur_seq = 0, .next_seq = U64_MAX };
static struct file *bfile;
static loff_t bpos = DUMP_BYTE_OFF;
static DEFINE_MUTEX(p12_lock);
static DEFINE_MUTEX(lql_lock);
static DEFINE_SPINLOCK(spmi_lock);
static bool spmi_busy_warned;
static bool spmi_linux_owned;

static int rescue_seconds = 120;
module_param(rescue_seconds, int, 0644);
static bool enable_p12_dump;
module_param(enable_p12_dump, bool, 0644);

void liquid_msm8974_usb_log_status(void);

static void clear_dload_set_reason(u32 reason)
{
	if (!imem_va)
		return;
	writel(0, imem_va + IMEM_DLOAD0);
	writel(0, imem_va + IMEM_DLOAD1);
	writel(0, imem_va + IMEM_EMERG + 0x00);
	writel(0, imem_va + IMEM_EMERG + 0x04);
	writel(0, imem_va + IMEM_EMERG + 0x08);
	writel(0, imem_va + IMEM_CAUSE);
	writel(reason, imem_va + IMEM_REASON);
	wmb();
}

static void pet_hw_wdt(void)
{
	if (wdt_va) {
		writel(1, wdt_va + 0x04);
		wmb();
	}
}

static void feed_lqlog(void)
{
	int total, n;
	char tmp[1024];
	size_t len;
	static int lq_off = 0;

	if (!lqlog_va)
		return;
	if (!mutex_trylock(&lql_lock))
		return;
	while (lq_off < LQLOG_MAX - 1024) {
		len = 0;
		if (!kmsg_dump_get_line(&lql_iter, true, tmp, sizeof(tmp), &len) || !len)
			break;
		n = min_t(int, (int)len, LQLOG_MAX - 1024 - lq_off);
		memcpy_toio(lqlog_va + 4096 + lq_off, tmp, n);
		lq_off += n;
	}
	memcpy_toio(lqlog_va, "LQKMSG61", 8);
	total = lq_off;
	writel(total, lqlog_va + 8);
	wmb();
	mutex_unlock(&lql_lock);
}

/* SPMI v1 arbiter: EXT_WRITEL=0, EXT_READL=1 (bc=0 means 1 byte). */
static int spmi_wait_done_v1(u32 off)
{
	int i;
	u32 st;

	for (i = 0; i < 5000; i++) {
		st = readl_relaxed(spmi_va + off + 0x08);
		if (st & 1) {
			if (st & 0x0e)
				return -EIO;
			return 0;
		}
		udelay(1);
	}
	return -ETIMEDOUT;
}

static int spmi_try_acquire(unsigned long *flags)
{
	spin_lock_irqsave(&spmi_lock, *flags);
	if (spmi_linux_owned) {
		spin_unlock_irqrestore(&spmi_lock, *flags);
		return -EBUSY;
	}
	return 0;
}

static void spmi_release(unsigned long flags)
{
	spin_unlock_irqrestore(&spmi_lock, flags);
}

static int spmi_read1_v1(u8 sid, u16 addr, u8 *val)
{
	u32 cmd;
	int rc;
	unsigned long flags;

	if (!spmi_va)
		return -ENODEV;
	if (spmi_try_acquire(&flags))
		return -EBUSY;
	cmd = (1u << 27) | ((u32)(sid & 0xf) << 20) | ((u32)addr << 4);
	writel_relaxed(cmd, spmi_va + 0x800 + 0x00);
	rc = spmi_wait_done_v1(0x800);
	if (rc == 0)
		*val = readl_relaxed(spmi_va + 0x800 + 0x18) & 0xff;
	spmi_release(flags);
	return rc;
}

static int spmi_write1_v1(u8 sid, u16 addr, u8 val)
{
	u32 cmd;
	int rc;
	unsigned long flags;

	if (!spmi_va)
		return -ENODEV;
	if (spmi_try_acquire(&flags))
		return -EBUSY;
	writel_relaxed(val, spmi_va + 0x800 + 0x10);
	wmb();
	cmd = (0u << 27) | ((u32)(sid & 0xf) << 20) | ((u32)addr << 4);
	writel_relaxed(cmd, spmi_va + 0x800 + 0x00);
	rc = spmi_wait_done_v1(0x800);
	spmi_release(flags);
	return rc;
}

static void pmic_configure_warm_reset(void)
{
	u8 rev2 = 0xff, v = 0xff;
	u16 rst_en;
	int r1, r2, r3;

	/* PM8941 PON is SID 0, base 0x0800 (qcom,system-reset in stock DT). */
	r1 = spmi_read1_v1(0, 0x0801, &rev2);
	rst_en = (rev2 == 0x00) ? 0x085a : 0x085b;
	r2 = spmi_read1_v1(0, rst_en, &v);
	if (r2 == 0)
		spmi_write1_v1(0, rst_en, v & ~0x80);
	udelay(600);
	if (spmi_read1_v1(0, 0x085a, &v) == 0)
		spmi_write1_v1(0, 0x085a, (v & 0xf0) | 0x01); /* WARM_RESET = 1 */
	if (spmi_read1_v1(0, rst_en, &v) == 0)
		spmi_write1_v1(0, rst_en, v | 0x80);
	udelay(100);
	r3 = spmi_read1_v1(0, 0x085a, &v);
	if (!spmi_busy_warned || atomic_read(&dying) > 0) {
		spmi_busy_warned = true;
		printk(KERN_EMERG "LQRESCUE: PMIC warm-reset rev2=0x%02x r=%d/%d/%d ps0x85a=0x%02x\n",
		       rev2, r1, r2, r3, v);
	}
}

static int write_raw_chunk(const void *buf, u32 len, loff_t off)
{
	loff_t p = off;
	ssize_t ret;

	if (!bfile)
		return -ENODEV;
	ret = kernel_write(bfile, buf, len, &p);
	return ret < 0 ? (int)ret : 0;
}

static void flush_kmsg_safe(void)
{
	char *line, *hdr;
	int total, cur, n;
	size_t len;
	u32 *h;

	if (!bfile || atomic_read(&dying) > 2)
		return;
	if (!mutex_trylock(&p12_lock))
		return;
	line = kmalloc(1024, GFP_ATOMIC);
	hdr = kzalloc(4096, GFP_ATOMIC);
	if (!line || !hdr)
		goto out_free;
	while (atomic_read(&kmsg_len) < DUMP_MAX_BYTES - 4096) {
		len = 0;
		if (!kmsg_dump_get_line(&p12_iter, true, line, 1000, &len) || !len)
			break;
		cur = atomic_read(&kmsg_len);
		n = min_t(int, (int)len, DUMP_MAX_BYTES - 4096 - cur);
		memcpy(kbuf + cur, line, n);
		atomic_set(&kmsg_len, cur + n);
	}
	total = atomic_read(&kmsg_len);
	if (total > 0) {
		h = (u32 *)hdr;
		h[0] = 0x4c513644; /* LQ6D */
		h[1] = total;
		h[2] = DUMP_MAX_BYTES;
		h[3] = (u32)jiffies;
		memcpy(hdr + 16, "LQ612_KMSG_V3", 13);
		write_raw_chunk(hdr, 4096, bpos);
		write_raw_chunk(kbuf, total, bpos + 4096);
	}
out_free:
	kfree(line);
	kfree(hdr);
	mutex_unlock(&p12_lock);
}

static void __noreturn hard_reset_hw(u32 reason)
{
	int cnt = atomic_inc_return(&dying);

	if (cnt == 1 || cnt == 3) {
		clear_dload_set_reason(reason);
		flush_kmsg_safe();
		feed_lqlog();
	}
	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		wmb();
	}
	pmic_configure_warm_reset();
	clear_dload_set_reason(reason);

	if (pshold_va) {
		writel(0, pshold_va);
		wmb();
	}
	mdelay(2500);
	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		writel(1, wdt_va + 0x04);
		writel(32768 * 2, wdt_va + 0x10);
		writel(32768, wdt_va + 0x14);
		writel(1, wdt_va + 0x08);
		wmb();
	}
	if (pshold_va)
		writel(0, pshold_va);
	mdelay(10000);
	panic("LQRESCUE: all reset methods exhausted");
}

static int sys_off_rescue_cb(struct sys_off_data *data)
{
	u32 reason = REASON_NORMAL;

	atomic_set(&dying, 5);
	if (data && data->cmd) {
		if (!strncmp(data->cmd, "bootloader", 10) ||
		    !strncmp(data->cmd, "fastboot", 8))
			reason = REASON_FASTBOOT;
		else if (!strncmp(data->cmd, "recovery", 8))
			reason = 0x77665502U;
	}
	flush_kmsg_safe();
	feed_lqlog();
	pmic_configure_warm_reset();
	clear_dload_set_reason(reason);
	if (pshold_va) {
		writel(0, pshold_va);
		wmb();
	}
	mdelay(3000);
	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		writel(1, wdt_va + 0x04);
		writel(32768, wdt_va + 0x10);
		writel(8192, wdt_va + 0x14);
		writel(1, wdt_va + 0x08);
		wmb();
	}
	mdelay(5000);
	return NOTIFY_DONE;
}

static int panic_rescue_notify(struct notifier_block *nb, unsigned long action, void *data)
{
	pr_emerg("LQRESCUE: panic notifier invoked\n");
	hard_reset_hw(REASON_FASTBOOT);
}

static struct notifier_block panic_rescue_nb = {
	.notifier_call = panic_rescue_notify,
	.priority = 1000,
};

static struct file *open_p12_write(void)
{
	const char *paths[] = {
		"/dev/block/mmcblk0p12",
		"/dev/block/platform/msm_sdcc.1/by-name/system",
	};
	int i;
	struct file *f;

	f = bdev_file_open_by_dev(MKDEV(179, 12),
				  BLK_OPEN_READ | BLK_OPEN_WRITE, NULL, NULL);
	if (!IS_ERR(f)) {
		pr_emerg("LQRESCUE: opened 179:12 for raw kmsg dump\n");
		return f;
	}
	for (i = 0; i < ARRAY_SIZE(paths); i++) {
		f = bdev_file_open_by_path(paths[i],
					   BLK_OPEN_READ | BLK_OPEN_WRITE, NULL, NULL);
		if (!IS_ERR(f)) {
			pr_emerg("LQRESCUE: opened %s for raw kmsg dump\n", paths[i]);
			return f;
		}
	}
	return ERR_PTR(-ENOENT);
}

static struct kobject *lq_kobj;

static int unbound_dev_cb(struct device *dev, void *data)
{
	const char *compat = NULL;
	if (dev->driver || !dev->of_node ||
	    !of_device_is_available(dev->of_node))
		return 0;
	of_property_read_string(dev->of_node, "compatible", &compat);
	pr_emerg("LQRESCUE: UNBOUND platform dev %s compat=%s state=%d\n",
		 dev_name(dev), compat ? compat : "?", dev->state_synced);
	return 0;
}

static ssize_t rescue_seconds_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%d\n", rescue_seconds);
}

static ssize_t rescue_seconds_store(struct kobject *kobj, struct kobj_attribute *attr,
				    const char *buf, size_t count)
{
	int v;

	if (kstrtoint(buf, 0, &v))
		return -EINVAL;
	rescue_seconds = v;
	if (v == 0) {
		if (wdt_va) {
			writel(0, wdt_va + 0x08);
			wmb();
		}
		clear_dload_set_reason(REASON_NORMAL);
	} else if (v > 0) {
		if (wdt_va) {
			writel(32768 * (v + 15), wdt_va + 0x10);
			writel(32768 * (v + 15), wdt_va + 0x14);
			pet_hw_wdt();
			writel(1, wdt_va + 0x08);
			wmb();
		}
		clear_dload_set_reason(REASON_FASTBOOT);
	}
	return count;
}

static struct kobj_attribute rescue_seconds_attr = __ATTR_RW(rescue_seconds);

static struct attribute *lq_attrs[] = {
	&rescue_seconds_attr.attr,
	NULL,
};
static struct attribute_group lq_group = { .attrs = lq_attrs };

static int rescue_kthread(void *unused)
{
	int ticks = 0, open_tries = 0;
	unsigned long start_jiffies = jiffies;
	long timeout_ticks = 0;

	if (rescue_seconds > 0)
		timeout_ticks = msecs_to_jiffies((unsigned long)rescue_seconds * 1000L);
	while (!kthread_should_stop()) {
		if (rescue_seconds != 0) {
			clear_dload_set_reason(REASON_FASTBOOT);
			pet_hw_wdt();
		}
		feed_lqlog();

		if (enable_p12_dump && !bfile && open_tries < 200) {
			struct file *f;
			mutex_lock(&p12_lock);
			if (!bfile) {
				f = open_p12_write();
				if (!IS_ERR(f))
					bfile = f;
			}
			mutex_unlock(&p12_lock);
			open_tries++;
		} else if (bfile && rescue_seconds != 0) {
			flush_kmsg_safe();
		}

		if (rescue_seconds > 0 &&
		    time_after(jiffies, start_jiffies + timeout_ticks)) {
			pr_emerg("LQRESCUE: timeout (%d s) reached, hard resetting to bootloader\n",
				 rescue_seconds);
			hard_reset_hw(REASON_FASTBOOT);
		}
		ticks++;
		msleep(200);
		if (ticks == 25 || ticks == 100)
			liquid_msm8974_usb_log_status();
		if (ticks == 25) {
			sys_mount("debugfs", "/sys/kernel/debug", "debugfs", 0, NULL);
			struct file *df = filp_open("/sys/kernel/debug/devices_deferred", O_RDONLY, 0);
			if (!IS_ERR(df)) {
				char *dbuf = kmalloc(8192, GFP_KERNEL);
				loff_t pos = 0;
				ssize_t n = dbuf ? kernel_read(df, dbuf, 8191, &pos) : -ENOMEM;
				if (n > 0) {
					dbuf[n] = 0;
					pr_emerg("LQRESCUE: devices_deferred (5s): %s\n", dbuf);
				} else {
					pr_emerg("LQRESCUE: devices_deferred read=%zd\n", n);
				}
				kfree(dbuf);
				filp_close(df, NULL);
			} else {
				pr_emerg("LQRESCUE: open devices_deferred err=%ld\n", PTR_ERR(df));
			}
			bus_for_each_dev(&platform_bus_type, NULL, NULL, unbound_dev_cb);
		}
	}
	return 0;
}

static int scm_atomic2(u32 svc, u32 cmd, u32 a1, u32 a2)
{
	u32 cmd_reg = ((((svc << 10) | (cmd & 0x3ff)) << 12) | (0x2 << 8) | BIT(5) | 2);
	u32 context_id = 0;
	register u32 r0 asm("r0") = cmd_reg;
	register u32 r1 asm("r1") = (u32)(uintptr_t)&context_id;
	register u32 r2 asm("r2") = a1;
	register u32 r3 asm("r3") = a2;

	asm volatile(
		".arch_extension sec\n"
		"smc #0\n"
		: "+r"(r0)
		: "r"(r1), "r"(r2), "r"(r3)
		: "memory", "cc");
	return (int)r0;
}

static int __init rescue_early_init(void)
{
	u32 wdt_sts = 0;
	int scm_rc;

	imem_va = ioremap(IMEM_PHYS, 0x1000);
	pshold_va = ioremap(PSHOLD_PHYS, 0x1000);
	spmi_va = ioremap(SPMI_BASE, 0x1000);
	wdt_va = ioremap(KPSS_WDT_PHYS, 0x1000);
	lqlog_va = ioremap(LQLOG_PHYS, LQLOG_MAX + 4096);

	/* 1. Tell TZ to let watchdog bite instead of bark-only debug mode. */
	scm_rc = scm_atomic2(1 /* SCM_SVC_BOOT */, 0x9 /* WDOG_DEBUG_BOOT_PART */, 1, 0);

	/* 2. Configure PMIC PS_HOLD reset type = WARM_RESET while we are still early. */
	pmic_configure_warm_reset();

	/* 3. Clear dload magic, set fastboot restart reason. */
	clear_dload_set_reason(REASON_FASTBOOT);

	/* 4. Turn ON hardware watchdog immediately. */
	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		writel(1, wdt_va + 0x04);
		writel(WDT_TICK_HZ * rescue_seconds, wdt_va + 0x10);
		writel(WDT_TICK_HZ * rescue_seconds, wdt_va + 0x14);
		writel(1, wdt_va + 0x08);
		wmb();
		wdt_sts = readl(wdt_va + 0x0c);
	}

	if (lqlog_va) {
		memcpy_toio(lqlog_va, "LQKMSG61", 8);
		writel(0, lqlog_va + 8);
		wmb();
	}
	printk(KERN_EMERG "LQRESCUE: early init ok scm_wdog_dis=%d wdt_sts=0x%x timeout=%ds\n",
	       scm_rc, wdt_sts, rescue_seconds);
	return 0;
}
early_initcall(rescue_early_init);

static int __init rescue_late_init(void)
{
	/* Hand SPMI arbiter exclusively to the kernel's SPMI driver from now on. */
	spmi_linux_owned = true;
	kbuf = vmalloc(DUMP_MAX_BYTES);
	if (!kbuf)
		return -ENOMEM;
	memset(kbuf, 0, 4096);
	register_sys_off_handler(SYS_OFF_MODE_RESTART, 250, sys_off_rescue_cb, NULL);
	atomic_notifier_chain_register(&panic_notifier_list, &panic_rescue_nb);
	bus_for_each_dev(&platform_bus_type, NULL, NULL, unbound_dev_cb);
	lq_kobj = kobject_create_and_add("lqrescue", kernel_kobj);
	if (lq_kobj)
		sysfs_create_group(lq_kobj, &lq_group);
	kthread_run(rescue_kthread, NULL, "lq-rescue");
	pr_emerg("LQRESCUE: late init ok, kthread petting HW wdt, timeout=%ds\n", rescue_seconds);
	return 0;
}
late_initcall(rescue_late_init);
