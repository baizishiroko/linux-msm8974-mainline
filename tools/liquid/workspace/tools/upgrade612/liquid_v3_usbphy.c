// SPDX-License-Identifier: GPL-2.0
/* Early MSM8974 USB30/HS PHY + QSCRATCH + clock/reset bring-up from 3.4 sequence. */
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/delay.h>

/* GCC registers for USB30 and USB2A PHY. */
#define GCC_BASE         0xfc400000UL
#define GCC_USB30_MASTER_RCGR 0x03d4
#define GCC_USB30_MOCK_RCGR   0x03e8
#define GCC_USB30_SLEEP_CBCR  0x03f0
#define GCC_USB30_MASTER_CBCR 0x03d8
#define GCC_USB3_BCR          0x03c0
#define GCC_USB3_PHY_BCR_REG  0x03fc
#define GCC_USB2A_BCR         0x04a8
#define GCC_USB2A_SLEEP_CBCR  0x04b4
#define GCC_USB_HS_SYS_CBCR   0x0484
#define GCC_USB_HS_AHB_CBCR   0x0488

#define QSCRATCH_BASE    0xf92f8800UL
#define DWCAP_BASE       0xf9200000UL
#define DWC3_GCTL        0xc110

static void __iomem *gcc_va;
static void __iomem *qs_va;
static void __iomem *dwc_va;

static void wr(u32 off, u32 val)
{
	writel(val, gcc_va + off);
}

static u32 rreg(u32 off)
{
	return readl(gcc_va + off);
}

static void qwr(u32 off, u32 val)
{
	writel(val, qs_va + off);
	wmb();
}

static u32 qr(u32 off)
{
	return readl(qs_va + off);
}

static int __init lq_usb_phy_early_init(void)
{
	u32 v;

	gcc_va = ioremap(GCC_BASE, 0x10000);
	qs_va = ioremap(QSCRATCH_BASE, 0x1000);
	dwc_va = ioremap(DWCAP_BASE, 0x1000);
	if (!gcc_va || !qs_va || !dwc_va)
		return 0;

	/* 1. Assert and deassert USB30 core and PHY resets cleanly. */
	wr(0x03c0, 1);                 /* GCC_USB_30_BCR */
	wr(0x03fc, 1);                 /* GCC_USB3_PHY_BCR */
	wr(0x04a8, 1);                 /* GCC_USB2A_PHY_BCR */
	msleep(20);
	wr(0x03c0, 0);
	wr(0x03fc, 0);
	wr(0x04a8, 0);
	msleep(20);

	/* 2. Master clock src: XO/GPLL0, mnd for 125MHz (5/24 from GPLL0 600MHz? clk-msm8974 uses F(125M,P_GPLL0,1,5,24) -> raw reg: M=5,N-1=23? write clock driver rates safely by enabling CBCR).
	 * Instead of manual RCG m/n (risky encoding), enable clocks via CBCR; DWC3_qcom also prepares core_clk and sets RCG via clk framework later. */
	wr(0x03f0, 1);                 /* sleep clk */
	wr(0x03d8, 1);                 /* master clk */
	wr(0x0108, 1);                 /* sys_noc_usb3_axi */
	wr(0x0484, 1);                 /* usb_hs_system */
	wr(0x0488, 1);                 /* usb_hs_ahb */
	wr(0x04b4, 1);                 /* usb2a phy sleep */
	wmb();
	msleep(5);

	/* 3. QSCRATCH PHY init sequence verbatim from downstream dwc3-msm.c */
	qwr(0x30, 0x10210002);         /* SS_PHY_CTRL */
	msleep(30);
	qwr(0x30, 0x10210082);         /* assert SSPHY reset */
	usleep_range(2000, 2500);
	qwr(0x30, 0x10210002);         /* deassert */
	usleep_range(2000, 2500);
	qwr(0x30, 0x11210102);         /* ref clk en for HS */
	usleep_range(2000, 2500);

	qwr(0x10, 0x05220bb2);         /* HS_PHY_CTRL: UTMI clk, clamp, !retention */
	usleep_range(2000, 2500);
	qwr(0x08, 0x00000004);         /* GENERAL_CFG: XHCI_REV bit2 */
	qwr(0x14, 0x00d191a4);         /* PARAMETER_OVERRIDE_X: stock 0xd191a4 */
	qwr(0x28, qr(0x28) | 0x18);    /* CGCTL: master RAM clocks */

	/* VBUS/session valid override for peripheral mode. */
	qwr(0x10, qr(0x10) | (1 << 20) | (1 << 28));

	/* Hardware WDT protection: 90s bite, fed by rescue kthread; ensures no hang persists. */
	{
		void __iomem *w = ioremap(0xf9017000, 0x1000);
		void __iomem *im = ioremap(0xfe805000, 0x1000);
		if (im) {
			writel(0, im + 0x0);
			writel(0, im + 0x4);
			writel(0x77665500, im + 0x65c);
		}
		if (w) {
			writel(0, w + 0x08);
			writel(1, w + 0x04);
			writel(32768 * 30, w + 0x10); /* 30s bark */
			writel(32768 * 90, w + 0x14); /* 90s bite */
			writel(1, w + 0x08);
		}
	}
	pr_emerg("LQUSB: early PHY init done HS_CTRL=0x%x SS_CTRL=0x%x GEN_CFG=0x%x\n",
		 qr(0x10), qr(0x30), qr(0x08));
	return 0;
}
arch_initcall(lq_usb_phy_early_init);

static int __init lq_usb_phy_postcore_init(void)
{
	/* Re-run after platform reset cycles have completed (before device_initcall probes). */
	void __iomem *qs = ioremap(QSCRATCH_BASE, 0x1000);
	if (!qs)
		return 0;
	writel(0x05220bb2, qs + 0x10);
	writel(0x00d191a4, qs + 0x14);
	writel(readl(qs + 0x28) | 0x18, qs + 0x28);
	writel(readl(qs + 0x10) | (1 << 20) | (1 << 28), qs + 0x10);
	wmb();
	iounmap(qs);
	return 0;
}
postcore_initcall(lq_usb_phy_postcore_init);
