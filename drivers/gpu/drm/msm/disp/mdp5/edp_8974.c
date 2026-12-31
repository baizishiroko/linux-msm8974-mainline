// SPDX-License-Identifier: GPL-2.0-only
/* MSM8974 LIQUID fixed-panel eDP transmitter (MDP5 interface 0). */

#include <linux/backlight.h>
#include <linux/clk.h>
#include <linux/completion.h>
#include <linux/component.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/interrupt.h>
#include <linux/iopoll.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/regulator/consumer.h>

#include <drm/display/drm_dp_helper.h>
#include <drm/drm_bridge.h>
#include <drm/drm_connector.h>

#include "msm_drv.h"

#define EDP_MAINLINK_CTRL	0x004
#define EDP_STATE_CTRL		0x008
#define EDP_CFG_CTRL		0x00c
#define EDP_PHY_CTRL		0x074
#define EDP_READY		0x084
#define EDP_AUX_CTRL		0x300
#define EDP_AUX_IRQ		0x308
#define EDP_VIDEO_IRQ		0x30c
#define EDP_AUX_DATA		0x314
#define EDP_AUX_TRANS		0x318
#define EDP_PHY_PD		0x52c
#define EDP_PLL_CTRL		0x620
#define EDP_PLL_STATUS		0x6c0
#define AUX_DONE		BIT(3)
#define AUX_ERRORS		(BIT(6) | BIT(9) | BIT(12) | BIT(15) | BIT(27))
#define AUX_STATUS		(AUX_DONE | AUX_ERRORS)
#define AUX_GO			BIT(9)
#define AUX_INDEX_WRITE		BIT(31)
#define LIQUID_LANES		2

struct liquid_edp {
	struct drm_bridge bridge;
	struct device *dev;
	void __iomem *base;
	struct regulator *vdda;
	struct gpio_desc *enable;
	struct backlight_device *backlight;
	struct clk_bulk_data clocks[3];
	struct completion aux_done;
	u32 aux_status;
	int irq;
	bool powered;
	bool trained;
};

static const struct drm_display_mode liquid_mode = {
	DRM_MODE("1920x1080", DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED,
		 138530, 1920, 1968, 2000, 2080, 0, 1080, 1088, 1102, 1110, 0,
		 DRM_MODE_FLAG_PHSYNC | DRM_MODE_FLAG_PVSYNC),
};

static struct liquid_edp *to_edp(struct drm_bridge *bridge)
{
	return container_of(bridge, struct liquid_edp, bridge);
}

static irqreturn_t edp_irq(int irq, void *data)
{
	struct liquid_edp *edp = data;
	u32 status = readl(edp->base + EDP_AUX_IRQ) & AUX_STATUS;

	if (!status)
		return IRQ_NONE;

	/* The hardware latches AUX status only with its mask bits set. */
	writel(status << 1, edp->base + EDP_AUX_IRQ);
	writel(0, edp->base + EDP_AUX_TRANS);
	edp->aux_status = status;
	complete(&edp->aux_done);
	return IRQ_HANDLED;
}

/* One native AUX request. The first RX FIFO entry holds the reply header. */
static int edp_aux(struct liquid_edp *edp, bool read, u32 addr, u8 *buf, size_t len)
{
	void __iomem *base = edp->base;
	u32 header = (addr >> 16) & 0xf;
	int i;

	if (!len || len > DP_AUX_MAX_PAYLOAD_BYTES)
		return -EINVAL;
	if (read)
		header |= BIT(4);

	/* Each interrupt uses adjacent status, acknowledge and enable bits. */
	reinit_completion(&edp->aux_done);
	writel(AUX_STATUS << 1, base + EDP_AUX_IRQ);
	writel(AUX_INDEX_WRITE | (header << 8), base + EDP_AUX_DATA);
	writel(addr & 0xff00, base + EDP_AUX_DATA);
	writel((addr & 0xff) << 8, base + EDP_AUX_DATA);
	writel((len - 1) << 8, base + EDP_AUX_DATA);
	if (!read) {
		for (i = 0; i < len; i++)
			writel(buf[i] << 8, base + EDP_AUX_DATA);
	}

	writel(AUX_STATUS << 2, base + EDP_AUX_IRQ);
	writel(AUX_GO, base + EDP_AUX_TRANS);
	if (!wait_for_completion_timeout(&edp->aux_done, msecs_to_jiffies(50))) {
		dev_err(edp->dev, "DPCD %#x timeout, irq=%#x trans=%#x aux=%#x\n",
			addr, readl(base + EDP_AUX_IRQ), readl(base + EDP_AUX_TRANS),
			readl(base + 0x324));
		writel(0, base + EDP_AUX_IRQ);
		writel(0, base + EDP_AUX_TRANS);
		synchronize_irq(edp->irq);
		return -ETIMEDOUT;
	}
	if (edp->aux_status & AUX_ERRORS) {
		dev_err(edp->dev, "DPCD %#x status %#x\n", addr, edp->aux_status);
		return -EIO;
	}

	if (read) {
		writel(AUX_INDEX_WRITE | BIT(0), base + EDP_AUX_DATA);
		readl(base + EDP_AUX_DATA);
		for (i = 0; i < len; i++)
			buf[i] = readl(base + EDP_AUX_DATA) >> 8;
	}

	return 0;
}

static int edp_write_byte(struct liquid_edp *edp, u32 addr, u8 val)
{
	return edp_aux(edp, false, addr, &val, 1);
}

static int edp_train_pattern(struct liquid_edp *edp, unsigned int pattern,
			     u8 *swing, u8 *emphasis)
{
	static const u8 drive[] = { 0x14, 0x18, 0x1a, 0x1e };
	bool recovery = pattern == DP_TRAINING_PATTERN_1;
	u8 status[DP_LINK_STATUS_SIZE], lanes[LIQUID_LANES];
	u32 ready;
	int ret, i;

	writel(BIT(pattern - 1), edp->base + EDP_STATE_CTRL);
	ret = readl_poll_timeout(edp->base + EDP_READY, ready,
				 ready & BIT(pattern + 2), 50, 30000);
	if (ret)
		return ret;

	for (i = 0; i < 6; i++) {
		u8 level = *swing | (*emphasis << DP_TRAIN_PRE_EMPHASIS_SHIFT);

		if (*swing == 3)
			level |= DP_TRAIN_MAX_SWING_REACHED;
		if (*emphasis == 3 - *swing)
			level |= DP_TRAIN_MAX_PRE_EMPHASIS_REACHED;
		writel(3 * (1 + *emphasis), edp->base + 0x510);
		writel(drive[*swing + *emphasis], edp->base + 0x514);
		memset(lanes, level, sizeof(lanes));
		ret = edp_aux(edp, false, DP_TRAINING_LANE0_SET, lanes, sizeof(lanes));
		if (ret)
			return ret;
		if (!i) {
			ret = edp_write_byte(edp, DP_TRAINING_PATTERN_SET,
					     DP_LINK_SCRAMBLING_DISABLE | pattern);
			if (ret)
				return ret;
		}

		usleep_range(4000, 4500);
		ret = edp_aux(edp, true, DP_LANE0_1_STATUS, status, sizeof(status));
		if (ret)
			return ret;
		if (recovery ? drm_dp_clock_recovery_ok(status, LIQUID_LANES) :
		    drm_dp_channel_eq_ok(status, LIQUID_LANES)) {
			dev_info(edp->dev, "training %u lanes=%#x align=%u\n",
				 pattern, status[0], status[2] & 1);
			return 0;
		}
		*swing = max(drm_dp_get_adjust_request_voltage(status, 0),
			     drm_dp_get_adjust_request_voltage(status, 1));
		*emphasis = max(drm_dp_get_adjust_request_pre_emphasis(status, 0),
				drm_dp_get_adjust_request_pre_emphasis(status, 1))
			    >> DP_TRAIN_PRE_EMPHASIS_SHIFT;
		*emphasis = min_t(u8, *emphasis, 3 - *swing);
	}

	return -EIO;
}

static int edp_train(struct liquid_edp *edp)
{
	u8 config[] = { DP_LINK_BW_2_7, LIQUID_LANES | DP_LANE_COUNT_ENHANCED_FRAME_EN };
	u8 caps[3], swing = 0, emphasis = 0;
	int ret, stop;

	ret = edp_aux(edp, true, DP_DPCD_REV, caps, sizeof(caps));
	if (ret)
		return ret;
	dev_info(edp->dev, "DPCD rev=%#x rate=%#x lanes=%#x\n", caps[0], caps[1], caps[2]);
	if (caps[1] < DP_LINK_BW_2_7 || (caps[2] & DP_MAX_LANE_COUNT_MASK) < LIQUID_LANES)
		return -ENODEV;

	ret = edp_write_byte(edp, DP_SET_POWER, DP_SET_POWER_D0);
	if (ret)
		return ret;
	usleep_range(1000, 1500);
	ret = edp_aux(edp, false, DP_LINK_BW_SET, config, sizeof(config));
	if (ret)
		return ret;
	writel(0, edp->base + EDP_STATE_CTRL);
	ret = edp_write_byte(edp, DP_TRAINING_PATTERN_SET, DP_TRAINING_PATTERN_DISABLE);
	if (ret)
		return ret;
	usleep_range(1000, 1500);
	ret = edp_train_pattern(edp, DP_TRAINING_PATTERN_1, &swing, &emphasis);
	if (!ret) {
		writel(0, edp->base + EDP_STATE_CTRL);
		ret = edp_train_pattern(edp, DP_TRAINING_PATTERN_2, &swing, &emphasis);
	}
	writel(ret ? 0 : BIT(6), edp->base + EDP_STATE_CTRL);
	stop = edp_write_byte(edp, DP_TRAINING_PATTERN_SET, DP_TRAINING_PATTERN_DISABLE);

	return ret ?: stop;
}

static int edp_pll_start(struct liquid_edp *edp)
{
	/* Reference, SDM, spread spectrum and calibration for 1.35 GHz. */
	static const struct {
		u16 offset;
		u8 val;
	} pll[] = {
		{ 0x664, 0x0d }, { 0x600, 0x01 }, { 0x638, 0x36 },
		{ 0x63c, 0x62 }, { 0x640, 0x00 }, { 0x644, 0x28 },
		{ 0x648, 0x00 }, { 0x64c, 0x80 }, { 0x650, 0x00 },
		{ 0x654, 0x00 }, { 0x658, 0x00 }, { 0x66c, 0x12 },
		{ 0x674, 0x01 }, { 0x684, 0x5a }, { 0x688, 0x00 },
		{ 0x68c, 0x60 }, { 0x690, 0x00 }, { 0x694, 0x46 },
		{ 0x698, 0x05 }, { 0x65c, 0x10 }, { 0x660, 0x1a },
		{ 0x604, 0x00 }, { 0x628, 0x00 }, { 0x624, 0x01 },
	};
	static const u8 start[] = { 1, 5, 7, 15 };
	void __iomem *base = edp->base;
	u32 status;
	int i, attempt;

	writel(5, base + EDP_PHY_CTRL);
	usleep_range(1000, 1500);
	writel(0, base + EDP_PHY_CTRL);
	writel(3, base + EDP_AUX_CTRL);
	usleep_range(1000, 1500);
	writel(0, base + EDP_AUX_CTRL);
	writel(2, base + EDP_MAINLINK_CTRL);
	usleep_range(1000, 1500);
	writel(0, base + EDP_MAINLINK_CTRL);
	writel(1, base + EDP_AUX_CTRL);
	writel(0, base + EDP_VIDEO_IRQ);
	writel(0, base + EDP_AUX_IRQ);
	writel(0, base + EDP_AUX_TRANS);
	for (i = 0; i < ARRAY_SIZE(pll); i++)
		writel(pll[i].val, base + pll[i].offset);

	writel(0x3f, base + EDP_PHY_PD);
	writel(1, base + 0x528);
	for (attempt = 0; attempt < 3; attempt++) {
		for (i = 0; i < ARRAY_SIZE(start); i++) {
			writel(start[i], base + EDP_PLL_CTRL);
			usleep_range(100, 150);
		}
		if (!readl_poll_timeout(base + EDP_PLL_STATUS, status,
					status & BIT(0), 100, 12000))
			return 0;
	}

	return -ETIMEDOUT;
}

static void edp_setup_link(struct liquid_edp *edp)
{
	const struct drm_display_mode *m = &liquid_mode;
	void __iomem *base = edp->base;
	int i;

	for (i = 0; i < 4; i++)
		writel(i < LIQUID_LANES ? 0 : 7, base + 0x404 + i * 0x40);

	/* Synchronous RGB666, two HBR lanes and enhanced framing. */
	writel(1, base + 0x2c);
	writel(3, base + 0x510);
	writel(0x64, base + 0x514);
	writel(0x6c, base + 0x518);
	writel(0x57, base + EDP_CFG_CTRL);
	writel(0x217, base + 0x14);
	writel(0x21a, base + 0x18);
	writel(m->vtotal << 16 | m->htotal, base + 0x1c);
	writel((m->vtotal - m->vsync_start) << 16 | (m->htotal - m->hsync_start),
	       base + 0x20);
	writel((m->vsync_end - m->vsync_start) << 16 | (m->hsync_end - m->hsync_start),
	       base + 0x24);
	writel(m->vdisplay << 16 | m->hdisplay, base + 0x28);
	gpiod_set_value_cansleep(edp->enable, 1);
	writel(1, base + EDP_MAINLINK_CTRL);
	writel(1, base + 0x304);
}

static void edp_link_off(struct liquid_edp *edp)
{
	writel(0, edp->base + EDP_STATE_CTRL);
	writel(0, edp->base + EDP_MAINLINK_CTRL);
	gpiod_set_value_cansleep(edp->enable, 0);
	clk_bulk_disable_unprepare(ARRAY_SIZE(edp->clocks), edp->clocks);
	writel(0, edp->base + EDP_AUX_CTRL);
	writel(0, edp->base + EDP_PLL_CTRL);
	writel(0xc0, edp->base + EDP_PHY_PD);
	regulator_disable(edp->vdda);
	pm_runtime_put(edp->dev->parent);
	edp->powered = false;
	edp->trained = false;
}

static void edp_pre_enable(struct drm_bridge *bridge)
{
	struct liquid_edp *edp = to_edp(bridge);
	struct device *dev = edp->dev;
	int ret, i;

	/* Panel stayed powered and trained across DPMS; MDP5 restores video timing. */
	if (edp->powered && edp->trained) {
		dev_info(dev, "eDP resume: link retained\n");
		return;
	}

	dev_info(dev, "eDP cold pre-enable\n");
	ret = pm_runtime_resume_and_get(dev->parent);
	if (ret < 0)
		goto fail;
	ret = regulator_enable(edp->vdda);
	if (ret)
		goto put_pm;
	ret = clk_bulk_prepare_enable(ARRAY_SIZE(edp->clocks), edp->clocks);
	if (ret)
		goto vdda_off;
	gpiod_set_value_cansleep(edp->enable, 1);
	msleep(100);
	ret = edp_pll_start(edp);
	if (ret) {
		dev_err(dev, "PLL failed to lock\n");
		goto power_off;
	}
	edp->powered = true;
	for (i = 0; i < 3; i++) {
		if (i) {
			writel(0, edp->base + EDP_STATE_CTRL);
			writel(2, edp->base + EDP_MAINLINK_CTRL);
			usleep_range(1000, 1500);
			writel(0, edp->base + EDP_MAINLINK_CTRL);
		}
		edp_setup_link(edp);
		msleep(100);
		ret = edp_train(edp);
		if (!ret) {
			edp->trained = true;
			return;
		}
	}
	dev_err(dev, "link training failed: %d, ready=%#x aux=%#x\n", ret,
		readl(edp->base + EDP_READY), readl(edp->base + 0x324));
	edp_link_off(edp);
	return;

power_off:
	clk_bulk_disable_unprepare(ARRAY_SIZE(edp->clocks), edp->clocks);
	writel(0, edp->base + EDP_PLL_CTRL);
	writel(0xc0, edp->base + EDP_PHY_PD);
vdda_off:
	regulator_disable(edp->vdda);
put_pm:
	pm_runtime_put(dev->parent);
fail:
	dev_err(dev, "eDP power up failed: %d\n", ret);
}

static void edp_enable(struct drm_bridge *bridge)
{
	struct liquid_edp *edp = to_edp(bridge);
	int ret;

	if (!edp->trained)
		return;
	msleep(40);
	ret = backlight_enable(edp->backlight);
	dev_info(edp->dev, "1920x1080 video=%#x backlight=%d\n",
		 readl(edp->base + EDP_VIDEO_IRQ), ret);
}

static void edp_disable(struct drm_bridge *bridge)
{
	struct liquid_edp *edp = to_edp(bridge);

	dev_info(edp->dev, "eDP disable trained=%d powered=%d\n",
		 edp->trained, edp->powered);
	if (edp->trained)
		backlight_disable(edp->backlight);
}

static void edp_post_disable(struct drm_bridge *bridge)
{
	struct liquid_edp *edp = to_edp(bridge);

	if (!edp->powered)
		return;
	/* Keep mainlink registers, clocks, GPIO and training untouched; MDP5 gates timing. */
}

static int edp_get_modes(struct drm_bridge *bridge, struct drm_connector *connector)
{
	struct drm_display_mode *mode = drm_mode_duplicate(connector->dev, &liquid_mode);

	if (!mode)
		return -ENOMEM;
	connector->display_info.bpc = 6;
	drm_mode_probed_add(connector, mode);
	return 1;
}

static enum drm_mode_status edp_mode_valid(struct drm_bridge *bridge,
					   const struct drm_display_info *info,
					   const struct drm_display_mode *mode)
{
	return drm_mode_equal(mode, &liquid_mode) ? MODE_OK : MODE_BAD;
}

static const struct drm_bridge_funcs edp_funcs = {
	.get_modes = edp_get_modes,
	.mode_valid = edp_mode_valid,
	.pre_enable = edp_pre_enable,
	.enable = edp_enable,
	.disable = edp_disable,
	.post_disable = edp_post_disable,
};

static int edp_bind(struct device *dev, struct device *master, void *data)
{
	struct msm_drm_private *priv = dev_get_drvdata(master);
	struct liquid_edp *edp = dev_get_drvdata(dev);

	priv->edp = &edp->bridge;
	return 0;
}

static void edp_unbind(struct device *dev, struct device *master, void *data)
{
	struct msm_drm_private *priv = dev_get_drvdata(master);

	priv->edp = NULL;
}

static const struct component_ops edp_ops = {
	.bind = edp_bind,
	.unbind = edp_unbind,
};

static int edp_probe(struct platform_device *pdev)
{
	static const unsigned long rates[] = { 19200000, 270000000, 138530000 };
	struct device *dev = &pdev->dev;
	struct liquid_edp *edp;
	int ret, i;

	if (!of_machine_is_compatible("qcom,msm8974-liquid-bringup"))
		return -ENODEV;
	edp = devm_kzalloc(dev, sizeof(*edp), GFP_KERNEL);
	if (!edp)
		return -ENOMEM;
	edp->dev = dev;
	edp->base = devm_platform_ioremap_resource(pdev, 0);
	if (IS_ERR(edp->base))
		return PTR_ERR(edp->base);
	edp->vdda = devm_regulator_get(dev, "vdda");
	if (IS_ERR(edp->vdda))
		return dev_err_probe(dev, PTR_ERR(edp->vdda), "missing PHY supply\n");
	edp->enable = devm_gpiod_get(dev, "enable", GPIOD_OUT_LOW);
	if (IS_ERR(edp->enable))
		return dev_err_probe(dev, PTR_ERR(edp->enable), "missing enable GPIO\n");
	edp->backlight = devm_of_find_backlight(dev);
	if (IS_ERR_OR_NULL(edp->backlight))
		return dev_err_probe(dev, edp->backlight ? PTR_ERR(edp->backlight) : -ENODEV,
				     "missing backlight\n");
	edp->clocks[0].id = "aux";
	edp->clocks[1].id = "link";
	edp->clocks[2].id = "pixel";
	ret = devm_clk_bulk_get(dev, ARRAY_SIZE(edp->clocks), edp->clocks);
	if (ret)
		return dev_err_probe(dev, ret, "missing eDP clocks\n");
	for (i = 0; i < ARRAY_SIZE(rates); i++) {
		ret = clk_set_rate(edp->clocks[i].clk, rates[i]);
		if (ret)
			return dev_err_probe(dev, ret, "setting %s rate\n", edp->clocks[i].id);
	}
	init_completion(&edp->aux_done);
	edp->irq = platform_get_irq(pdev, 0);
	if (edp->irq < 0)
		return edp->irq;
	ret = devm_request_irq(dev, edp->irq, edp_irq, 0, dev_name(dev), edp);
	if (ret)
		return dev_err_probe(dev, ret, "requesting AUX interrupt\n");
	edp->bridge.funcs = &edp_funcs;
	edp->bridge.ops = DRM_BRIDGE_OP_MODES;
	edp->bridge.type = DRM_MODE_CONNECTOR_eDP;
	edp->bridge.of_node = dev->of_node;
	platform_set_drvdata(pdev, edp);
	ret = devm_drm_bridge_add(dev, &edp->bridge);
	if (ret)
		return ret;
	dev_info(dev, "link=%lu pixel=%lu\n", clk_get_rate(edp->clocks[1].clk),
		 clk_get_rate(edp->clocks[2].clk));
	return component_add(dev, &edp_ops);
}

static void edp_remove(struct platform_device *pdev)
{
	component_del(&pdev->dev, &edp_ops);
}

static const struct of_device_id edp_match[] = {
	{ .compatible = "qcom,msm8974-liquid-edp" },
	{ }
};
MODULE_DEVICE_TABLE(of, edp_match);

struct platform_driver msm_edp_8974_driver = {
	.probe = edp_probe,
	.remove_new = edp_remove,
	.driver = {
		.name = "msm8974-edp",
		.of_match_table = edp_match,
	},
};
