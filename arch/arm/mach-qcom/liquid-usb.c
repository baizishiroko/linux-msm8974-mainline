// SPDX-License-Identifier: GPL-2.0
/* LIQUID 6.12 MSM8974 DWC3 USB bring-up v5:
 * - Never touch QSCRATCH/DWC3 MMIO until BCR deasserted and CBCR clocks verified on.
 * - Direct MMIO clock setup bypasses NOC halt-status false warnings.
 * - Step markers written straight to reserved DDR (0x7e280000) survive any hard hang.
 * - PHY initialization runs between the QCOM parent reset and DWC3 core probe.
 */
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/delay.h>
#include <linux/iopoll.h>
#include <linux/clk.h>
#include <linux/of.h>
#include <linux/of_clk.h>
#include <linux/regulator/consumer.h>
#include <linux/soc/qcom/msm8974-liquid.h>

#define GCC_BASE             0xfc400000UL
#define QSCRATCH_BASE        0xf92f8800UL

/* GCC offsets (from stock 3.4 clock-8974.c) */
#define USB_30_BCR           0x03c0
#define SYS_NOC_USB3_CBCR    0x0108
#define USB30_MASTER_CBCR    0x03c8
#define USB30_SLEEP_CBCR     0x03cc
#define USB2A_PHY_SLEEP_CBCR 0x04ac
#define USB30_MOCK_UTMI_CBCR 0x03d0
#define USB30_M_CMD_RCGR     0x03d4
#define USB30_M_CFG_RCGR     0x03d8
#define USB30_M_M_REG        0x03dc
#define USB30_M_N_REG        0x03e0
#define USB30_M_D_REG        0x03e4
#define USB30_U_CMD_RCGR     0x03e8
#define USB30_U_CFG_RCGR     0x03ec
#define GPLL0_MODE_REG       0x0000
#define GPLL0_STATUS_REG     0x001c

#define QSCRATCH_GENERAL_CFG   0x08
#define QSCRATCH_HS_PHY_CTRL   0x10
#define QSCRATCH_PARAM_OVR_X   0x14
#define QSCRATCH_CGCTL         0x28
#define QSCRATCH_SS_PHY_CTRL   0x30

#define TRACE_PHYS 0x7e280000UL

static void __iomem *gcc_va;
static void __iomem *qs_va;
static void __iomem *tr_va;
static void __iomem *core_va;
static bool usb_ready;
static int tr_idx;

static void tr(u32 step, u32 val)
{
	if (!tr_va)
		return;
	writel(step, tr_va + 0x100 + tr_idx * 8);
	writel(val, tr_va + 0x104 + tr_idx * 8);
	tr_idx = (tr_idx + 1) & 0xff;
	wmb();
}

static void gcc_enable_branch(u32 off)
{
	writel(readl(gcc_va + off) | 1, gcc_va + off);
	wmb();
	udelay(20);
}

static int gcc_bring_up_clocks(void)
{
	u32 v;
	int i, gpll_locked = 0;

	gcc_va = ioremap(GCC_BASE, 0x10000);
	if (!gcc_va)
		return -ENOMEM;

	tr(0x100, readl(gcc_va + GPLL0_MODE_REG));

	/* Vote GPLL0 via APCS_GPLL_ENA_VOTE. MSM8974 boots GPLL0 in FSM mode
	 * (GPLL0_MODE bit20 = PLL_VOTE_FSM_ENA); only program manual mode bits
	 * when FSM is disabled. Mode bits: OUTCTRL=BIT(0), BYPASSNL=BIT(1), RESET_N=BIT(2).
	 */
	writel(readl(gcc_va + 0x1480) | BIT(0), gcc_va + 0x1480);
	wmb();
	v = readl(gcc_va + GPLL0_MODE_REG);
	if (!(v & BIT(20)) && !(v & BIT(2))) {
		writel(v | BIT(2), gcc_va + GPLL0_MODE_REG);
		wmb();
		udelay(10);
		writel(readl(gcc_va + GPLL0_MODE_REG) | BIT(1), gcc_va + GPLL0_MODE_REG);
		wmb();
		udelay(60);
		writel(readl(gcc_va + GPLL0_MODE_REG) | BIT(0), gcc_va + GPLL0_MODE_REG);
		wmb();
	}
	for (i = 0; i < 200; i++) {
		if (readl(gcc_va + GPLL0_STATUS_REG) & BIT(17)) {
			gpll_locked = 1;
			break;
		}
		udelay(2);
	}
	tr(0x101, (gpll_locked ? 1 : 0) | (readl(gcc_va + GPLL0_MODE_REG) << 8));

	/* CFG_RCGR: bits[10:8]=src_sel (0=XO, 1=GPLL0), bits[4:0]=hid_div
	 * (rate * 2 / (hid_div + 1)), bits[13:12]=MND mode.
	 */
	if (gpll_locked) {
		/* master: 600MHz * 5/24 = 125MHz, hid_div=1 (0x1), src_sel=1, dual-edge (0x2000) */
		writel(5, gcc_va + USB30_M_M_REG);
		writel(~(24 - 5) & 0xff, gcc_va + USB30_M_N_REG);
		writel(0xe7, gcc_va + USB30_M_D_REG);
		writel(0x2101, gcc_va + USB30_M_CFG_RCGR);
		writel(readl(gcc_va + USB30_M_CMD_RCGR) | BIT(0), gcc_va + USB30_M_CMD_RCGR);
		wmb();
		for (i = 0; i < 500; i++) {
			if (!(readl(gcc_va + USB30_M_CMD_RCGR) & BIT(0)))
				break;
			udelay(1);
		}

		/* mock_utmi: 600MHz / 10 = 60MHz -> hid_div = 2*10-1 = 0x13, src_sel = 1 -> 0x113 */
		writel(0x113, gcc_va + USB30_U_CFG_RCGR);
		writel(readl(gcc_va + USB30_U_CMD_RCGR) | BIT(0), gcc_va + USB30_U_CMD_RCGR);
		wmb();
		for (i = 0; i < 500; i++) {
			if (!(readl(gcc_va + USB30_U_CMD_RCGR) & BIT(0)))
				break;
			udelay(1);
		}
	}
	tr(0x102, readl(gcc_va + USB30_M_CFG_RCGR));
	tr(0x103, readl(gcc_va + USB30_M_CMD_RCGR));
	tr(0x104, readl(gcc_va + USB30_U_CFG_RCGR));
	tr(0x105, readl(gcc_va + USB30_U_CMD_RCGR));
	tr(0x106, readl(gcc_va + GPLL0_STATUS_REG));

	/* Deassert USB30 block reset (BCR bit0=0). */
	tr(0x110, readl(gcc_va + USB_30_BCR));
	writel(0, gcc_va + USB_30_BCR);
	wmb();
	udelay(100);
	tr(0x111, readl(gcc_va + USB_30_BCR));

	/* Enable AXI iface clock first (parent branch), then master, mock_utmi, sleep. */
	gcc_enable_branch(SYS_NOC_USB3_CBCR);
	tr(0x112, readl(gcc_va + SYS_NOC_USB3_CBCR));
	gcc_enable_branch(USB30_MASTER_CBCR);
	tr(0x113, readl(gcc_va + USB30_MASTER_CBCR));
	gcc_enable_branch(USB30_MOCK_UTMI_CBCR);
	tr(0x114, readl(gcc_va + USB30_MOCK_UTMI_CBCR));
	gcc_enable_branch(USB30_SLEEP_CBCR);
	tr(0x115, readl(gcc_va + USB30_SLEEP_CBCR));
	gcc_enable_branch(USB2A_PHY_SLEEP_CBCR);
	tr(0x116, readl(gcc_va + USB2A_PHY_SLEEP_CBCR));
	/* Extra settle, then re-read branch CBCRs (NOC FSM may still be transitioning at 80ms). */
	msleep(20);
	tr(0x117, readl(gcc_va + USB30_MASTER_CBCR));
	tr(0x118, readl(gcc_va + USB30_MOCK_UTMI_CBCR));
	tr(0x119, readl(gcc_va + USB30_SLEEP_CBCR));
	tr(0x11a, readl(gcc_va + USB2A_PHY_SLEEP_CBCR));
	tr(0x11b, readl(gcc_va + USB30_U_CMD_RCGR));
	tr(0x11c, readl(gcc_va + USB30_U_CFG_RCGR));

	return 0;
}

static void qscratch_init_exact(void)
{
	qs_va = ioremap(QSCRATCH_BASE, 0x1000);
	if (!qs_va) {
		tr(0x200, 0xdead);
		return;
	}

	/* Exact stock dwc3_msm_qscratch_reg_init sequence, with step markers around each write. */
	tr(0x200, 0x1);
	writel(0x10210002, qs_va + QSCRATCH_SS_PHY_CTRL);
	wmb();
	msleep(30);
	tr(0x201, readl(qs_va + QSCRATCH_SS_PHY_CTRL));

	writel(0x10210082, qs_va + QSCRATCH_SS_PHY_CTRL);
	wmb();
	usleep_range(2000, 2200);
	tr(0x202, 0x2);

	writel(0x10210002, qs_va + QSCRATCH_SS_PHY_CTRL);
	wmb();
	usleep_range(2000, 2200);
	tr(0x203, 0x3);

	writel(0x11210102, qs_va + QSCRATCH_SS_PHY_CTRL);
	wmb();
	usleep_range(2000, 2200);
	tr(0x204, readl(qs_va + QSCRATCH_SS_PHY_CTRL));

	writel(0x05220bb2, qs_va + QSCRATCH_HS_PHY_CTRL);
	wmb();
	usleep_range(2000, 2200);
	tr(0x205, readl(qs_va + QSCRATCH_HS_PHY_CTRL));

	/* XHCI_REV = 1 */
	writel(0x4, qs_va + QSCRATCH_GENERAL_CFG);
	wmb();
	udelay(100);
	tr(0x206, readl(qs_va + QSCRATCH_GENERAL_CFG));

	writel(0x00d191a4, qs_va + QSCRATCH_PARAM_OVR_X);
	wmb();
	tr(0x207, readl(qs_va + QSCRATCH_PARAM_OVR_X));

	writel(readl(qs_va + QSCRATCH_CGCTL) | 0x18, qs_va + QSCRATCH_CGCTL);
	wmb();
	tr(0x208, readl(qs_va + QSCRATCH_CGCTL));
}


static int __init lq_usb_early_clks(void)
{
	int rc;

	if (!of_machine_is_compatible("qcom,msm8974-liquid-bringup"))
		return 0;

	tr_va = ioremap(TRACE_PHYS, 0x1000);
	if (tr_va)
		memset_io(tr_va, 0, 0x1000);
	tr(0x001, jiffies);
	rc = gcc_bring_up_clocks();
	tr(0x002, rc);
	pr_emerg("LQUSBv5: early GCC clocks/BCR setup rc=%d (no QSCRATCH MMIO touched)\n", rc);
	return 0;
}
early_initcall(lq_usb_early_clks);

static int phy_cr_command(u32 offset)
{
	u32 value;

	writel(1, qs_va + offset);
	return readl_poll_timeout(qs_va + offset, value, !value, 1, 10000);
}

static int phy_cr_update(u32 address, u32 mask, u32 bits)
{
	u32 value;
	int ret;

	writel(address, qs_va + 0x3c);
	ret = phy_cr_command(0x44);
	if (ret)
		return ret;
	/* The first CR read is unreliable on this PHY revision. */
	ret = phy_cr_command(0x4c);
	if (ret)
		return ret;
	readl(qs_va + 0x40);
	ret = phy_cr_command(0x4c);
	if (ret)
		return ret;
	value = (readl(qs_va + 0x40) & ~mask) | bits;
	writel(value, qs_va + 0x3c);
	ret = phy_cr_command(0x48);
	if (!ret)
		ret = phy_cr_command(0x50);
	pr_emerg("LQUSBCR: address=%04x value=%04x rc=%d\n", address, value, ret);
	return ret;
}

static int ssphy_post_reset(void)
{
	int ret;

	ret = phy_cr_update(0x102d, BIT(7), BIT(7));
	if (!ret)
		ret = phy_cr_update(0x1010, 0xff0, 0x20);
	if (!ret)
		ret = phy_cr_update(0x1006, BIT(6) | (7 << 8),
				    BIT(7) | (3 << 8) | BIT(11));
	if (!ret)
		ret = phy_cr_update(0x1002, 0x3fff, (0x16 << 7) | 0x7f | BIT(14));
	if (!ret) {
		u32 value = readl(qs_va + 0x34);

		writel((value & ~0x07f03f07) | 0x07f01605, qs_va + 0x34);
	}
	return ret;
}

void liquid_msm8974_usb_phy_init(void)
{
	void __iomem *tcsr;
	int ret;

	if (!of_machine_is_compatible("qcom,msm8974-liquid-bringup"))
		return;

	tr(0x400, jiffies);
	pr_emerg("LQUSBv5: post-reset PHY initialization before DWC3 core probe\n");

	tcsr = ioremap(0xfd4ab000, sizeof(u32));
	if (tcsr) {
		writel(readl(tcsr) | BIT(0), tcsr);
		iounmap(tcsr);
	}
	tr(0x401, 1);

	if (!core_va)
		core_va = ioremap(0xf920c100, 0x1000);
	if (!core_va)
		return;
	/* Match the stock core/PHY reset ordering; modern CSFTRST resets only the device. */
	writel(readl(core_va + 0x10) | BIT(11), core_va + 0x10);
	qscratch_init_exact();
	if (!qs_va)
		return;
	writel(readl(core_va + 0x1c0) | BIT(31), core_va + 0x1c0);
	writel(readl(core_va + 0x100) | BIT(31), core_va + 0x100);
	msleep(100);
	writel(readl(core_va + 0x1c0) & ~BIT(31), core_va + 0x1c0);
	writel(readl(core_va + 0x100) & ~BIT(31), core_va + 0x100);
	msleep(100);
	writel(readl(core_va + 0x10) & ~BIT(11), core_va + 0x10);
	ret = ssphy_post_reset();
	pr_emerg("LQUSBv5: full PHY reset and measured LIQUID CR setup rc=%d\n", ret);
	tr(0x402, 1);
	/* Stock 3.4 keeps GENERAL_CFG = 0x4 (XHCI_REV=1, PIPE_UTMI_CLK_SEL=0).
	 * With RPM diff_clk enabled (REF_USE_PAD), PIPE clock comes from SSPHY.
	 */
	writel(0x4, qs_va + QSCRATCH_GENERAL_CFG);
	wmb();
	tr(0x20d, readl(qs_va + QSCRATCH_GENERAL_CFG));
	pr_emerg("LQUSBv5: QSCRATCH init complete HS=0x%x SS=0x%x GEN=0x%x\n",
		 readl(qs_va + QSCRATCH_HS_PHY_CTRL),
		 readl(qs_va + QSCRATCH_SS_PHY_CTRL),
		 readl(qs_va + QSCRATCH_GENERAL_CFG));
}

void liquid_msm8974_usb_log_status(void)
{
	u32 dsts, dctl, dcfg, gctl;

	if (!smp_load_acquire(&usb_ready))
		return;
	dsts = readl(core_va + 0x60c);
	dctl = readl(core_va + 0x604);
	dcfg = readl(core_va + 0x600);
	gctl = readl(core_va + 0x10);
	pr_emerg("LQUSBSTATE: GEN=%08x HS=%08x SS=%08x GCTL=%08x U2=%08x U3=%08x\n",
		 readl(qs_va + 0x08), readl(qs_va + 0x10), readl(qs_va + 0x30),
		 gctl, readl(core_va + 0x100), readl(core_va + 0x1c0));
	pr_emerg("LQUSBSTATE: DCFG=%08x DCTL=%08x DSTS=%08x DEVTEN=%08x DALEPENA=%08x EVTCNT=%08x EVTSIZ=%08x\n",
		 dcfg, dctl, dsts, readl(core_va + 0x608),
		 readl(core_va + 0x620), readl(core_va + 0x30c), readl(core_va + 0x308));
	pr_emerg("LQUSBSTATE: GUCTL=%08x GUCTL1=%08x GFLADJ=%08x OCTL=%08x OSTS=%08x GHWP3=%08x U2PC0=%08x\n",
		 readl(core_va + 0x2c), readl(core_va + 0x1c), readl(core_va + 0x530),
		 readl(core_va + 0xb04), readl(core_va + 0xb10), readl(core_va + 0x4c),
		 readl(core_va + 0x100));
	if (gcc_va)
		pr_emerg("LQUSBSTATE: GCC M_CMD=%08x M_CFG=%08x U_CMD=%08x U_CFG=%08x M_CBCR=%08x U_CBCR=%08x S_CBCR=%08x\n",
			 readl(gcc_va + USB30_M_CMD_RCGR), readl(gcc_va + USB30_M_CFG_RCGR),
			 readl(gcc_va + USB30_U_CMD_RCGR),
			 readl(gcc_va + USB30_U_CFG_RCGR), readl(gcc_va + USB30_MASTER_CBCR),
			 readl(gcc_va + USB30_MOCK_UTMI_CBCR), readl(gcc_va + USB30_SLEEP_CBCR));
}


void liquid_msm8974_usb_post_gadget(void)
{
	if (!qs_va || !core_va)
		return;

	smp_store_release(&usb_ready, true);
	pr_emerg("LQUSBPOST: GEN=%08x HS=%08x SS=%08x GCTL=%08x U2=%08x U3=%08x\n",
		 readl(qs_va + QSCRATCH_GENERAL_CFG), readl(qs_va + QSCRATCH_HS_PHY_CTRL),
		 readl(qs_va + QSCRATCH_SS_PHY_CTRL),
		 readl(core_va + 0x10), readl(core_va + 0x100), readl(core_va + 0x1c0));
}

/* Read-only link monitoring from rescue kthread: never toggle RUN_STOP or
 * rewrite clock muxes while gadget/configfs owns the controller.
 */
void liquid_msm8974_usb_link_check(unsigned int attempt)
{
	if (!of_machine_is_compatible("qcom,msm8974-liquid-bringup") || !core_va)
		return;
	liquid_msm8974_usb_log_status();
}
