#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
echo "=== 6.12 clk-rcg.h ==="
sed -n '1,60p' $SRC/drivers/clk/qcom/clk-rcg.h
echo "=== 6.12 clk-rcg2 configure ==="
sed -n '396,465p' $SRC/drivers/clk/qcom/clk-rcg2.c
echo "=== stock 3.4 rcg offsets ==="
grep -n 'RCG_NS_OFFSET\|RCG_MD_OFFSET\|RCG_M_OFFSET\|RCG_N_OFFSET\|RCG_D_OFFSET\|RCG_CFG_OFFSET\|CMD_RCGR_OFFSET\|rcg_clk_set_rate\|update_config' $STOCK/arch/arm/mach-msm/clock.c $STOCK/arch/arm/mach-msm/clock.h | head -40
sed -n '860,895p' $STOCK/arch/arm/mach-msm/clock-8974.c
sed -n '1670,1695p' $STOCK/arch/arm/mach-msm/clock-8974.c
echo "=== 6.12 gcc_xo_gpll0_map ==="
sed -n '90,115p' $SRC/drivers/clk/qcom/gcc-msm8974.c