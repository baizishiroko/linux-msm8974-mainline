#!/usr/bin/env python3
"""Prepare OPP dependencies and the LIQUID PHY hook in a private overlay."""
from pathlib import Path
import sys


def prepare(source: Path, output: Path, symbol: str) -> None:
    text = source.read_text()
    start = text.index(f"config {symbol}\n")
    end = text.find("\nconfig ", start + 1)
    if end < 0:
        end = len(text)
    block = text[start:end]
    if "\tselect PM_OPP\n" not in block:
        position = block.index("\n\tselect ")
        block = block[:position] + "\n\tselect PM_OPP" + block[position:]
    output.write_text(text[:start] + block + text[end:])


if __name__ == "__main__":
    source, overlay = map(Path, sys.argv[1:])
    prepare(source / "drivers/mmc/host/Kconfig",
            overlay / "mmc-host.Kconfig", "MMC_SDHCI_MSM")
    prepare(source / "drivers/pmdomain/qcom/Kconfig",
            overlay / "qcom-pmdomain.Kconfig", "QCOM_RPMPD")
    usb = (source / "drivers/usb/dwc3/dwc3-qcom.c").read_text()
    declaration = "static int dwc3_qcom_probe(struct platform_device *pdev)"
    assert usb.count(declaration) == 1
    usb = usb.replace(declaration,
                      "void liquid_msm8974_usb_phy_init(void);\n\n" + declaration)
    anchor = "\tret = dwc3_qcom_of_register_core(pdev);"
    assert usb.count(anchor) == 1
    usb = usb.replace(anchor,
                      '\tif (of_machine_is_compatible("qcom,msm8974-liquid"))\n'
                      '\t\tliquid_msm8974_usb_phy_init();\n\n' + anchor)
    (overlay / "dwc3-qcom.c").write_text(usb)
