/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef __LINUX_SOC_QCOM_MSM8974_LIQUID_H
#define __LINUX_SOC_QCOM_MSM8974_LIQUID_H

#include <linux/kconfig.h>

#if IS_ENABLED(CONFIG_MSM8974_LIQUID_BRINGUP)
void liquid_msm8974_usb_phy_init(void);
void liquid_msm8974_usb_log_status(void);
#else
static inline void liquid_msm8974_usb_phy_init(void) { }
static inline void liquid_msm8974_usb_log_status(void) { }
#endif

#endif /* __LINUX_SOC_QCOM_MSM8974_LIQUID_H */
