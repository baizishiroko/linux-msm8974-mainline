// SPDX-License-Identifier: GPL-2.0
/* LIQUID 6.12 rescue: early HW watchdog -> warm-reset fastboot, reserved-RAM kmsg capture. */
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
#include <linux/fs.h>
#include <linux/moduleparam.h>
#include <linux/jiffies.h>
#include <linux/mutex.h>
#include <linux/kmsg_dump.h>
#include <linux/sysfs.h>
#include <linux/fdtable.h>
#include <linux/sched/task.h>
#include <linux/kobject.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/syscalls.h>
#include <linux/soc/qcom/msm8974-liquid.h>

#define IMEM_PHYS         0xfe805000UL
#define IMEM_DLOAD0       0x00
#define IMEM_DLOAD1       0x04
#define IMEM_REASON       0x65c
#define IMEM_EMERG        0xfe0
#define IMEM_CAUSE        0x66c
#define REASON_FASTBOOT   0x77665500U
#define REASON_NORMAL     0x12345678U
#define REASON_RECOVERY   0x77665502U
#define PON_WARM_RESET    1
#define PON_HARD_RESET    7

#define PSHOLD_PHYS       0xfc4ab000UL
#define SPMI_BASE         0xfc4cf000UL
#define KPSS_WDT_PHYS     0xf9017000UL
#define WDT_TICK_HZ       32768U
#define WDT_SAFE_BARK_SECONDS 25U
#define WDT_SAFE_BITE_SECONDS 30U

/* Warm-reset preserved RAM log mirror written by rescue (separate from lqram console). */
#define LQLOG_PHYS        0x7e800000UL
#define LQLOG_MAX         (1 * 1024 * 1024)

static void __iomem *imem_va;
static void __iomem *pshold_va;
static void __iomem *spmi_va;
static void __iomem *wdt_va;
static void __iomem *lqlog_va;

static atomic_t dying = ATOMIC_INIT(0);
static struct kmsg_dump_iter lql_iter = { .cur_seq = 0, .next_seq = U64_MAX };
static DEFINE_MUTEX(lql_lock);
static DEFINE_SPINLOCK(spmi_lock);
static bool spmi_busy_warned;

static int scm_atomic2(u32 svc, u32 cmd, u32 a1, u32 a2);
static int scm_atomic1(u32 svc, u32 cmd, u32 a1);

static int rescue_seconds = 120;
static int rescue_usb_poke;
static bool persistent;
module_param(persistent, bool, 0444);
MODULE_PARM_DESC(persistent, "bypass rescue watchdog and reboot overrides for flashed boot images");
module_param(rescue_usb_poke, int, 0644);
module_param(rescue_seconds, int, 0644);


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
	char tmp[512];
	size_t len;
	static int lq_off;

	if (!lqlog_va)
		return;
	if (!mutex_trylock(&lql_lock))
		return;
	while (lq_off < LQLOG_MAX - 512) {
		len = 0;
		if (!kmsg_dump_get_line(&lql_iter, true, tmp, sizeof(tmp), &len) || !len)
			break;
		if (!persistent &&
		    (strstr(tmp, "LQ_ANDROID_BOOT_COMPLETED") ||
		     strstr(tmp, "LQ_DISARM_RESCUE"))) {
			rescue_seconds = 0;
			if (wdt_va) {
				writel(0, wdt_va + 0x08);
				wmb();
			}
			clear_dload_set_reason(REASON_NORMAL);
		}
		n = min_t(int, (int)len, LQLOG_MAX - 512 - lq_off);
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
	const u32 ch = 0x800; /* v1 rw/obs channel (channel 0) */

	if (!spmi_va)
		return -ENODEV;
	if (spmi_try_acquire(&flags))
		return -EBUSY;
	cmd = (1u << 27) | ((u32)(sid & 0xf) << 20) | ((u32)addr << 4);
	writel_relaxed(cmd, spmi_va + ch + 0x00);
	for (rc = 0; rc < 5000; rc++) {
		u32 st = readl_relaxed(spmi_va + ch + 0x08);

		if (st & 1) {
			if (!(st & 0x0e))
				*val = readl_relaxed(spmi_va + ch + 0x18) & 0xff;
			else
				rc = -EIO;
			break;
		}
		udelay(1);
		rc = -ETIMEDOUT;
	}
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

static int pmic_set_reset_mode(u8 mode)
{
	u8 rev2 = 0xff, v = 0xff;
	u16 rst_en;
	int r1, r2, r3, r4;

	r1 = spmi_read1_v1(0, 0x0801, &rev2);
	rst_en = (rev2 == 0x00) ? 0x085a : 0x085b;
	r2 = spmi_read1_v1(0, rst_en, &v);
	if (r2 == 0)
		spmi_write1_v1(0, rst_en, v & ~0x80);
	/* LK 0x17240 always clears 0x85b bit7 before writing 0x85a */
	spmi_write1_v1(0, 0x085b, 0x00);
	udelay(300);
	r3 = spmi_write1_v1(0, 0x085a, mode);
	udelay(50);
	if (rst_en == 0x085b)
		r4 = spmi_write1_v1(0, 0x085b, 0x80);
	else
		r4 = spmi_write1_v1(0, 0x085a, mode | 0x80);
	udelay(100);
	spmi_read1_v1(0, 0x085a, &v);
	printk(KERN_EMERG "LQRESCUE: PMIC reset mode=%u rev2=0x%02x r=%d/%d/%d/%d ps0x85a=0x%02x\n",
	       mode, rev2, r1, r2, r3, r4, v);
	return (v & 0x0f) == mode ? 0 : -EIO;
}

static bool restarting;

static void __noreturn hard_reset_hw(u32 reason)
{
	u8 mode = (reason == REASON_FASTBOOT) ? PON_WARM_RESET : PON_HARD_RESET;
	u32 __iomem *tcsr;

	atomic_inc(&dying);
	feed_lqlog();

	/* Turn off KPSS watchdog while reconfiguring PMIC. */
	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		wmb();
	}
	pmic_set_reset_mode(mode);

	/* Clear dload cookies and write reason LAST (LK 0x870). */
	if (imem_va) {
		writel(0, imem_va + IMEM_DLOAD0);
		writel(0, imem_va + IMEM_DLOAD1);
		writel(0, imem_va + IMEM_EMERG);
		writel(0, imem_va + IMEM_EMERG + 0x04);
		writel(0, imem_va + IMEM_EMERG + 0x08);
		writel(0, imem_va + IMEM_CAUSE);
		writel(reason, imem_va + IMEM_REASON);
		wmb();
	}

	/* LK clears TCSR bit17 at 0xfc40780 (PON reset clear), never DISABLE_PMIC_ARBITER. */
	tcsr = ioremap(0xfc400000UL, 0x1000);
	if (tcsr) {
		writel(readl(tcsr + 0x780) & ~0x20000, tcsr + 0x780);
		wmb();
	}
	if (pshold_va) {
		writel(0, pshold_va);
		wmb();
	}
	mdelay(5000);
	if (wdt_va) {
		u32 t = (128 * WDT_TICK_HZ) / 1000;
		writel(0, wdt_va + 0x08);
		writel(1, wdt_va + 0x04);
		writel(t, wdt_va + 0x10);
		writel(t, wdt_va + 0x14);
		writel(1, wdt_va + 0x08);
		wmb();
	}
	mdelay(3000);
	panic("LQRESCUE: reset fallback exhausted");
}

static int sys_off_rescue_cb(struct sys_off_data *data)
{
	u32 reason = 0;
	u8 mode = PON_HARD_RESET;

	if (!persistent) {
		reason = REASON_FASTBOOT;
		if (data && data->cmd &&
		    (strncmp(data->cmd, "bootloader", 10) == 0 ||
		     strncmp(data->cmd, "fastboot", 8) == 0))
			reason = REASON_FASTBOOT;
		hard_reset_hw(reason);
	}

	/* Daily boot: match stock 3.4 & LK cold reset semantics.
	 * Normal restart: reason=0 (or stock 0x77665501), PMIC mode=7 (HARD_RESET).
	 * bootloader/fastboot: reason=0x77665500, PMIC mode=1 (LK warm reset into fastboot).
	 * recovery: reason=0x77665502, PMIC mode=7.
	 * Let msm-poweroff (priority 128) drive PS_HOLD after we finish SPMI writes.
	 */
	if (data && data->cmd) {
		if (!strncmp(data->cmd, "bootloader", 10) ||
		    !strncmp(data->cmd, "fastboot", 8)) {
			reason = REASON_FASTBOOT;
			mode = PON_WARM_RESET;
		} else if (!strncmp(data->cmd, "recovery", 8)) {
			reason = REASON_RECOVERY;
			mode = PON_HARD_RESET;
		}
	}
	restarting = true;
	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		wmb();
	}
	/* Keep TZ watchdog debug disabled like stock restart_v2 (do NOT halt arbiter). */
	scm_atomic2(1, 0x9, 1, 0);
	pmic_set_reset_mode(mode);
	clear_dload_set_reason(reason);
	/* Verify reason wasn't clobbered */
	pr_emerg("LQRESCUE: sys_off restart cmd=%s reason=0x%x imem=0x%x mode=%u\n",
		 data && data->cmd ? data->cmd : "(null)", reason,
		 imem_va ? readl(imem_va + IMEM_REASON) : 0, mode);
	return NOTIFY_DONE;
}

static int panic_rescue_notify(struct notifier_block *nb, unsigned long action, void *data)
{
	if (persistent)
		return NOTIFY_DONE;
	pr_emerg("LQRESCUE: panic notifier invoked\n");
	hard_reset_hw(REASON_FASTBOOT);
}

static struct notifier_block panic_rescue_nb = {
	.notifier_call = panic_rescue_notify,
	.priority = 1000,
};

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
			/* KPSS WDT has a 20-bit tick counter (max 0xfffff).  The rescue
			 * kthread enforces the user-visible software timeout; hardware
			 * stays armed as a short safety net and is petted by the kthread.
			 */
			writel(WDT_TICK_HZ * WDT_SAFE_BARK_SECONDS, wdt_va + 0x10);
			writel(WDT_TICK_HZ * WDT_SAFE_BITE_SECONDS, wdt_va + 0x14);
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
	int ticks = 0;
	unsigned long start_jiffies = jiffies;
	long timeout_ticks = 0;
	while (!kthread_should_stop()) {
		if (persistent) {
			feed_lqlog();
			msleep(500);
			continue;
		}
		if (restarting) {
			msleep(50);
			continue;
		}
		if (rescue_seconds != 0) {
			clear_dload_set_reason(REASON_FASTBOOT);
			pet_hw_wdt();
		}
		feed_lqlog();

		timeout_ticks = msecs_to_jiffies((unsigned long)rescue_seconds * 1000L);
		if (rescue_seconds > 0 &&
		    time_after(jiffies, start_jiffies + timeout_ticks)) {
			pr_emerg("LQRESCUE: timeout (%d s) reached, hard resetting to bootloader\n",
				 rescue_seconds);
			hard_reset_hw(REASON_FASTBOOT);
		}
		ticks++;
		msleep(200);
		if (rescue_usb_poke) {
			if (ticks == 20)
				liquid_msm8974_usb_post_gadget();
			if (ticks == 20 || ticks == 25 || ticks == 50 || ticks == 100 || ticks == 175)
				liquid_msm8974_usb_log_status();
		}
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

static __maybe_unused int scm_atomic1(u32 svc, u32 cmd, u32 a1)
{
	u32 cmd_reg = ((((svc << 10) | (cmd & 0x3ff)) << 12) | (0x1 << 8) | BIT(5) | 1);
	u32 context_id = 0;
	register u32 r0 asm("r0") = cmd_reg;
	register u32 r1 asm("r1") = (u32)(uintptr_t)&context_id;
	register u32 r2 asm("r2") = a1;

	asm volatile(
		".arch_extension sec\n"
		"smc #0\n"
		: "+r"(r0)
		: "r"(r1), "r"(r2)
		: "memory", "cc");
	return (int)r0;
}

static int __init rescue_early_init(void)
{
	u32 wdt_sts = 0;
	int scm_rc;

	if (!of_machine_is_compatible("qcom,msm8974-liquid"))
		return 0;

	imem_va = ioremap(IMEM_PHYS, 0x1000);
	pshold_va = ioremap(PSHOLD_PHYS, 0x1000);
	spmi_va = ioremap(SPMI_BASE, 0x1000);
	wdt_va = ioremap(KPSS_WDT_PHYS, 0x1000);
	lqlog_va = ioremap(LQLOG_PHYS, LQLOG_MAX + 4096);

	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		wmb();
	}
	if (lqlog_va) {
		memcpy_toio(lqlog_va, "LQKMSG61", 8);
		writel(0, lqlog_va + 8);
		wmb();
	}

	if (persistent) {
		/* Never force warm reset or fastboot reason in daily mode. Leave PMIC
		 * reset mode and IMEM boot reason in LK's clean state until sys_off.
		 */
		clear_dload_set_reason(0);
		pr_emerg("LQRESCUE: persistent daily mode: WDT off, clean IMEM, PMIC untouched\n");
		return 0;
	}

	scm_rc = scm_atomic2(1 /* SCM_SVC_BOOT */, 0x9 /* WDOG_DEBUG_BOOT_PART */, 1, 0);
	pmic_set_reset_mode(PON_WARM_RESET);
	clear_dload_set_reason(REASON_FASTBOOT);
	if (wdt_va && rescue_seconds > 0) {
		writel(0, wdt_va + 0x08);
		writel(1, wdt_va + 0x04);
		writel(WDT_TICK_HZ * WDT_SAFE_BARK_SECONDS, wdt_va + 0x10);
		writel(WDT_TICK_HZ * WDT_SAFE_BITE_SECONDS, wdt_va + 0x14);
		writel(1, wdt_va + 0x08);
		wmb();
		wdt_sts = readl(wdt_va + 0x0c);
	}
	printk(KERN_EMERG "LQRESCUE: early init ok scm_wdog_dis=%d wdt_sts=0x%x timeout=%ds\n",
	       scm_rc, wdt_sts, rescue_seconds);
	return 0;
}
early_initcall(rescue_early_init);

static int __init rescue_late_init(void)
{
	if (!of_machine_is_compatible("qcom,msm8974-liquid"))
		return 0;
	register_sys_off_handler(SYS_OFF_MODE_RESTART, 200, sys_off_rescue_cb, NULL);
	if (!persistent)
		atomic_notifier_chain_register(&panic_notifier_list, &panic_rescue_nb);
	if (!persistent) {
		bus_for_each_dev(&platform_bus_type, NULL, NULL, unbound_dev_cb);
		lq_kobj = kobject_create_and_add("lqrescue", kernel_kobj);
		if (lq_kobj) {
			int ret = sysfs_create_group(lq_kobj, &lq_group);
			if (ret)
				pr_warn("LQRESCUE: sysfs_create_group failed: %d\n", ret);
		}
	}
	kthread_run(rescue_kthread, NULL, persistent ? "lq-kmsg-mirror" : "lq-rescue");
	pr_emerg("LQRESCUE: late init done persistent=%d\n", persistent);
	return 0;
}
late_initcall(rescue_late_init);
