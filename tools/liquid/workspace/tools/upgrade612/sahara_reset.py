#!/usr/bin/env python3
"""Recover LIQUID from Qualcomm 05c6:9006 (Sahara crash-dump mode) via Sahara RESET (cmd 7)."""
import struct
import time
import serial
import serial.tools.list_ports as lp


def find_sahara_port():
    for p in lp.comports():
        if p.vid == 0x05C6 and p.pid == 0x9006:
            return p.device
    return None


def sahara_reset(port_name, timeout=8):
    with serial.Serial(port_name, 115200, timeout=0.5) as s:
        s.dtr = False
        s.rts = False
        deadline = time.time() + timeout
        sent_trigger = False
        while time.time() < deadline:
            if not sent_trigger:
                s.reset_input_buffer()
                s.write(b"\x00\x00")
                sent_trigger = True
            data = s.read(64)
            if len(data) >= 48:
                words = struct.unpack("<12I", data[:48])
                if words[0] == 1:
                    s.write(struct.pack("<12I", 2, 48, 2, 1, 0, 2, 0, 0, 0, 0, 0, 0))
                    time.sleep(0.3)
                    resp = s.read(64)
                    # If device sent MEMORY_DEBUG (cmd=9) or READY, RESET is still valid
                    s.reset_input_buffer()
                    s.write(struct.pack("<II", 7, 8))
                    return True
            time.sleep(0.2)
    return False


if __name__ == "__main__":
    p = find_sahara_port()
    if not p:
        print("NO_SAHARA_DEVICE")
        raise SystemExit(1)
    print("SAHARA_PORT", p)
    ok = sahara_reset(p)
    print("SAHARA_RESET_SENT", ok)
    raise SystemExit(0 if ok else 2)
