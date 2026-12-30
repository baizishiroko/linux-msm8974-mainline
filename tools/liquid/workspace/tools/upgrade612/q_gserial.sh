#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n -B5 -A25 "couldn't find an available UDC" $SRC/drivers/usb/gadget/composite.c $SRC/drivers/usb/gadget/legacy/serial.c $SRC/drivers/usb/gadget/udc/core.c 2>/dev/null
grep -n -B3 -A25 'g_serial_init\|usb_composite_probe' $SRC/drivers/usb/gadget/legacy/serial.c | head -60