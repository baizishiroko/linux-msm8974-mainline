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
static void __iomem *wdt_va;
static void __iomem *lqlog_va;

static atomic_t dying = ATOMIC_INIT(0);
static struct kmsg_dump_iter lql_iter = { .cur_seq = 0, .next_seq = U64_MAX };
static int lqlog_start_off;
static DEFINE_MUTEX(lql_lock);

static int scm_atomic2(u32 svc, u32 cmd, u32 a1, u32 a2);
static int scm_atomic1(u32 svc, u32 cmd, u32 a1);

static int rescue_seconds = 120;
static int rescue_usb_poke;
static bool persistent;
static bool disarm_on_boot = true;
module_param(persistent, bool, 0444);
MODULE_PARM_DESC(persistent, "bypass rescue watchdog and reboot overrides for flashed boot images");
module_param(rescue_usb_poke, int, 0644);
module_param(rescue_seconds, int, 0644);
module_param(disarm_on_boot, bool, 0444);
MODULE_PARM_DESC(disarm_on_boot, "disarm rescue watchdog automatically on LQ_ANDROID_BOOT_COMPLETED");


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
	static int lq_off = -1;

	if (!lqlog_va)
		return;
	if (lq_off < 0)
		lq_off = lqlog_start_off;
	if (!mutex_trylock(&lql_lock))
		return;
	while (lq_off < LQLOG_MAX - 512) {
		len = 0;
		if (!kmsg_dump_get_line(&lql_iter, true, tmp, sizeof(tmp), &len) || !len)
			break;
		if (!persistent &&
		    ((disarm_on_boot && strstr(tmp, "LQ_ANDROID_BOOT_COMPLETED")) ||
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

static bool restarting;

static void __noreturn rescue_reboot_bootloader(void)
{
	if (!atomic_xchg(&dying, 1)) {
		feed_lqlog();
		pr_emerg("LQRESCUE: rebooting to bootloader\n");
		kernel_restart("bootloader");
	}
	emergency_restart();
}

static int sys_off_rescue_cb(struct sys_off_data *data)
{
	/* PMIC reset type is configured by pm8941-pwrkey reboot notifier via regmap,
	 * IMEM reason by syscon-reboot-mode, PS_HOLD by msm-poweroff (prio 128).
	 * Only disarm the KPSS watchdog here and never touch SPMI directly.
	 */
	u32 imem_reason = REASON_NORMAL;

	if (data && data->cmd) {
		if (!strncmp(data->cmd, "bootloader", 10) ||
		    !strncmp(data->cmd, "fastboot", 8))
			imem_reason = REASON_FASTBOOT;
		else if (!strncmp(data->cmd, "recovery", 8))
			imem_reason = REASON_RECOVERY;
	}
	restarting = true;
	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		wmb();
	}
	/* Write exact IMEM reason after reboot_notifier_list (prio 0) and before
	 * msm-poweroff PS_HOLD (prio 128). Never touch PMIC regs here.
	 */
	if (imem_va) {
		writel(0, imem_va + IMEM_DLOAD0);
		writel(0, imem_va + IMEM_DLOAD1);
		writel(imem_reason, imem_va + IMEM_REASON);
		wmb();
	}
	pr_emerg("LQRESCUE: sys_off restart cmd=%s imem=%#x readback=%#x\n",
		 data && data->cmd ? data->cmd : "(null)", imem_reason,
		 imem_va ? readl(imem_va + IMEM_REASON) : 0);
	return NOTIFY_DONE;
}

static int panic_rescue_notify(struct notifier_block *nb, unsigned long action, void *data)
{
	if (persistent)
		return NOTIFY_DONE;
	pr_emerg("LQRESCUE: panic notifier invoked\n");
	rescue_reboot_bootloader();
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
		clear_dload_set_reason(REASON_NORMAL);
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
	while (!kthread_should_stop()) {
		if (persistent) {
			static unsigned int pusb_ticks;

			feed_lqlog();
			pusb_ticks++;
			if (pusb_ticks == 40 || pusb_ticks == 120 || pusb_ticks == 300 ||
			    (pusb_ticks > 300 && pusb_ticks % 1200 == 0))
				liquid_msm8974_usb_log_status();
			msleep(500);
			continue;
		}
		if (restarting) {
			msleep(50);
			continue;
		}
		if (rescue_seconds > 0 && !restarting) {
			pet_hw_wdt();
		}
		feed_lqlog();

		/* countdown semantics: rescue_seconds is remaining seconds until rescue reboot */
		{
			static int dec_acc;
			dec_acc += 200;
			if (dec_acc >= 1000) {
				dec_acc = 0;
				if (rescue_seconds > 0) {
					rescue_seconds--;
					if (rescue_seconds == 0) {
						pr_emerg("LQRESCUE: countdown expired, hard resetting to bootloader\n");
						rescue_reboot_bootloader();
					}
				}
			}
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
		wdt_va = ioremap(KPSS_WDT_PHYS, 0x1000);
	lqlog_va = ioremap(LQLOG_PHYS, LQLOG_MAX + 4096);

	if (wdt_va) {
		writel(0, wdt_va + 0x08);
		wmb();
	}
	if (lqlog_va) {
		int off = readl(lqlog_va + 8);
		if (memcmp(lqlog_va, "LQKMSG61", 8) || off < 0 || off > LQLOG_MAX - 8192)
			off = 0;
		memcpy_toio(lqlog_va + 4096 + off, "\n=== LQ BOOT ===\n", 16);
		lqlog_start_off = off + 16;
		wmb();
	}

	scm_rc = scm_atomic2(1 /* SCM_SVC_BOOT */, 0x9 /* WDOG_DEBUG_BOOT_PART */, 1, 0);
	/* Always clear stale dload/fastboot cookies at early boot. During a normal
	 * reboot, sys_off_rescue_cb writes the exact IMEM reason just before PS_HOLD.
	 * Writing REASON_FASTBOOT during normal uptime was what made an unexpected
	 * reset or hard power-off drop straight into fastboot.
	 */
	clear_dload_set_reason(REASON_NORMAL);
	if (persistent) {
		pr_emerg("LQRESCUE: persistent daily mode: KPSS WDT off, TZ scm=%d, IMEM reason cleared to normal\n",
			 scm_rc);
		return 0;
	}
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
