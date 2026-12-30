#!/usr/bin/env python3
"""Boot native candidate on verified LIQUID, capture CDC serial, then pull DDR logs via shell-free dump rescue."""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import serial
import serial.tools.list_ports as lp
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent))
from liquid_target import ADB, FB, run, adb_transports, identify_adb  # noqa: E402
from sahara_reset import sahara_reset  # noqa: E402

OUT_DIR = Path(r"G:\msm8974\out\upgrade-612-physical-03")
TMP_DIR = Path(r"G:\msm8974\out\tmpcheck")


def liquid_fb_devices():
    _, out = run([FB, "devices"], timeout=8)
    found = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == "fastboot":
            _, prod = run([FB, "-s", parts[0], "getvar", "product"], timeout=5)
            low = prod.lower()
            if "msm8974" in low or "liquid" in low:
                found.append(parts[0])
    return found


def pull_remote(tid, remote, local):
    local = Path(local)
    local.parent.mkdir(parents=True, exist_ok=True)
    if local.exists():
        local.unlink()
    rc, out = run([ADB, "-t", str(tid), "pull", remote, str(local)], timeout=45)
    if rc == 0 and local.exists() and local.stat().st_size > 0:
        return True
    return False


def find_dump_rescue_tid():
    """Return transport_id only for a LIQUID rescue that ran lqblk dump-logs (has /dev/lq_id.txt)."""
    for tid, serial_no, state in adb_transports():
        if not identify_adb(tid):
            continue
        tmp = TMP_DIR / f"lq_id_{tid}.txt"
        if pull_remote(tid, "/dev/lq_id.txt", tmp):
            txt = tmp.read_text(encoding="utf-8", errors="replace")
            if "Liquid" in txt:
                return tid
    return None


def find_liquid_adb_tid():
    for tid, serial_no, state in adb_transports():
        if identify_adb(tid):
            return tid, serial_no
    return None, None


def ensure_liquid_fb(timeout_s=90):
    deadline = time.time() + timeout_s
    rescue_reboot_sent = set()
    stock_adb_reboot_sent = set()
    while time.time() < deadline:
        fbs = liquid_fb_devices()
        if len(fbs) > 1:
            raise RuntimeError("Multiple LIQUID fastboot targets detected")
        if fbs:
            return fbs[0]
        # If our dump-rescue is online, ask adbd natively (no shell) to reboot to bootloader.
        rtid = find_dump_rescue_tid()
        if rtid is not None and rtid not in rescue_reboot_sent:
            print(f"[FB] dump-rescue tid={rtid} online -> adb reboot bootloader", flush=True)
            run([ADB, "-t", str(rtid), "reboot", "bootloader"], timeout=10)
            rescue_reboot_sent.add(rtid)
            time.sleep(3)
            continue
        # If stock 3.4 LIQUID is online (not our rescue), leave it alone; user controls stock boot.
        # (Avoid accidentally rebooting an unrelated boot loop repeatedly.)
        time.sleep(1.5)
    raise RuntimeError("LIQUID fastboot not found within timeout")


def cdc_ports():
    return [p.device for p in lp.comports() if (p.vid or 0) in (0x0525, 0x18D1)]


def sahara_ports():
    return [p.device for p in lp.comports() if (p.vid or 0) == 0x05C6 and (p.pid or 0) == 0x9006]


class SerialCapture:
    def __init__(self, path, baseline_ports):
        self.path = path
        self.baseline_ports = set(baseline_ports)
        self.new_ports_seen = set()
        self.stop = threading.Event()
        self.opened = {}
        self.failed = {}
        self.payload_bytes = 0
        self.open_events = 0
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=5)

    def _run(self):
        with self.path.open("wb", buffering=0) as logf:
            while not self.stop.is_set():
                for dev in cdc_ports():
                    if dev not in self.baseline_ports:
                        self.new_ports_seen.add(dev)
                    if dev in self.opened or time.time() - self.failed.get(dev, 0) < 3:
                        continue
                    try:
                        port = serial.Serial(dev, 115200, timeout=0.2, write_timeout=1)
                        port.dtr = True
                        self.opened[dev] = port
                        self.open_events += 1
                        logf.write(f"\n=== OPENED {dev} ===\n".encode())
                    except Exception as exc:
                        self.failed[dev] = time.time()
                        logf.write(f"\n=== OPEN FAIL {dev}: {exc} ===\n".encode())
                for dev, port in list(self.opened.items()):
                    try:
                        data = port.read(65536)
                        if data:
                            self.payload_bytes += len(data)
                            logf.write(data)
                    except Exception as exc:
                        logf.write(f"\n=== CLOSED {dev}: {exc} ===\n".encode())
                        try:
                            port.close()
                        except Exception:
                            pass
                        del self.opened[dev]
                time.sleep(0.2)
            for port in self.opened.values():
                try:
                    port.close()
                except Exception:
                    pass
            self.opened.clear()


def pull_ddr_logs_via_rescue(out_dir, run_tag):
    fser = ensure_liquid_fb(timeout_s=90)
    rescue_img = out_dir / "boot-rescue-dump.img"
    rc, out = run([FB, "-s", fser, "boot", str(rescue_img)], timeout=60)
    print(f"[RESCUE-DUMP] boot {rescue_img.name} rc={rc} {out.strip()}", flush=True)
    if rc != 0:
        return False
    target = None
    deadline = time.time() + 65
    while time.time() < deadline:
        target = find_dump_rescue_tid()
        if target is not None:
            break
        time.sleep(1.0)
    if target is None:
        print("[RESCUE-DUMP] verified dump-rescue /dev/lq_id.txt did not appear", flush=True)
        return False
    print(f"[RESCUE-DUMP] matched dump-rescue tid={target}; pulling files", flush=True)
    # Apply any live p12 patch staged on G: via watch-patch before pulling logs.
    stage_dir = Path(r"G:\msm8974\out\p12-patch-r9")
    if (stage_dir / "lq_patch.list").exists():
        for i in range(6):
            f = stage_dir / f"stage_{i}.bin"
            if f.exists():
                run([ADB, "-t", str(target), "push", str(f), f"/dev/lqstg_{i}"], timeout=15)
        run([ADB, "-t", str(target), "push", str(stage_dir / "lq_patch.list"), "/dev/lq_patch.list"], timeout=15)
        time.sleep(8)
        pull_remote(target, "/dev/lq_patch_result.txt", out_dir / f"{run_tag}_patch_result.txt")
        txt = out_dir / f"{run_tag}_patch_result.txt"
        if txt.exists():
            print(f"[P12-PATCH] {txt.read_text(encoding='utf-8', errors='replace').strip()}", flush=True)
    files = [
        ("lqr", "/dev/lq_lqr.bin"),
        ("usb_tr", "/dev/lq_usb_tr.bin"),
        ("lqr2", "/dev/lq_lqr2.bin"),
        ("lqlog", "/dev/lq_lqlog.bin"),
    ]
    ok = True
    # Small settle so oneshot dump finished writing (lq_id.txt is written first).
    time.sleep(2.0)
    for name, remote in files:
        ok_one = pull_remote(target, remote, out_dir / f"{run_tag}_{name}.bin")
        print(f"[RESCUE-DUMP] pull {remote} -> {ok_one}", flush=True)
        ok = ok and ok_one
    return ok


def parse_lqr(path):
    data = Path(path).read_bytes() if Path(path).exists() else b""
    if data[:8] != b"LQRM0001":
        return ""
    total = int.from_bytes(data[8:12], "little")
    wrapped = int.from_bytes(data[12:16], "little")
    body = data[4096:]
    cap = len(body)
    if cap <= 0:
        return ""
    raw = (body[total % cap:] + body[:total % cap]) if wrapped else body[:min(total, cap)]
    return raw.decode("utf-8", "replace")


def parse_lqr2(path):
    data = Path(path).read_bytes() if Path(path).exists() else b""
    if data[:8] != b"LQR20002":
        return ""
    pos = int.from_bytes(data[8:12], "little")
    return data[4096:4096 + min(pos, len(data) - 4096)].decode("utf-8", "replace")


def parse_lqlog(path):
    data = Path(path).read_bytes() if Path(path).exists() else b""
    if data[:8] != b"LQKMSG61":
        return ""
    total = int.from_bytes(data[8:12], "little")
    n = min(total, max(0, len(data) - 4096), 1024 * 1024)
    return data[4096:4096 + n].decode("utf-8", "replace")


def parse_trace(path):
    import struct
    data = Path(path).read_bytes() if Path(path).exists() else b""
    lines = []
    for off in range(0x100, min(len(data), 0x900), 8):
        step, val = struct.unpack_from("<II", data, off)
        if step or val:
            lines.append(f"trace[{step:#x}] = {val:#x}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--run", type=int, default=1)
    parser.add_argument("--observe-seconds", type=float, default=150)
    args = parser.parse_args()
    image = OUT_DIR / args.tag / "boot.img"
    assert image.exists(), f"missing {image}"
    run_tag = f"{args.tag}_run{args.run}"
    serial_path = OUT_DIR / f"{run_tag}_serial.log"
    baseline_cdc = cdc_ports()
    print(f"[PRE] baseline 0525 CDC ports={baseline_cdc}", flush=True)

    # If our dump-rescue is currently online, return to fastboot before starting.
    if not liquid_fb_devices():
        rtid = find_dump_rescue_tid()
        if rtid is not None:
            print(f"[PRE] dump-rescue tid={rtid} active -> reboot bootloader", flush=True)
            run([ADB, "-t", str(rtid), "reboot", "bootloader"], timeout=10)

    capture = SerialCapture(serial_path, baseline_cdc)
    capture.start()
    t0 = time.time()
    try:
        fser = ensure_liquid_fb(timeout_s=120)
        rc, out = run([FB, "-s", fser, "boot", str(image)], timeout=60)
        print(f"[BOOT] {image.name} rc={rc} {out.strip()}", flush=True)
        if rc != 0:
            raise RuntimeError("fastboot boot failed")

        timeline_path = OUT_DIR / f"{run_tag}_timeline.log"
        cdc_seen = False
        fb_first_seen = None
        sahara_seen = False
        sahara_reset_done = False
        liquid_adb_seen = False
        boot_completed_seen = False
        rescue_disarmed_written = False
        reboot_sent = False
        last_state = ""
        with timeline_path.open("w", encoding="utf-8") as timeline:
            while time.time() - t0 < args.observe_seconds:
                el = time.time() - t0
                ports = cdc_ports()
                new_cdc = [p for p in ports if p not in baseline_cdc]
                if ports:
                    cdc_seen = True
                s_ports = sahara_ports()
                if s_ports:
                    sahara_seen = True
                fbs = liquid_fb_devices()
                lad_tid, _ = find_liquid_adb_tid()
                if lad_tid is not None:
                    liquid_adb_seen = True
                    # On 6.12 verify /proc/cmdline via pull (no shell needed).
                    cmd = TMP_DIR / f"cmdline_{lad_tid}.txt"
                    if pull_remote(lad_tid, "/proc/cmdline", cmd):
                        ctxt = cmd.read_text(encoding="utf-8", errors="replace")
                        if "liquid.build=" in ctxt and not rescue_disarmed_written:
                            # Disarm kernel rescue timer through sysfs via ADB push? Use serial command instead.
                            pass
                    spath = serial_path.read_bytes() if serial_path.exists() else b""
                    if b"LQ_ANDROID_BOOT_COMPLETED" in spath:
                        boot_completed_seen = True
                state = f"fb={bool(fbs)} liq_adb={bool(lad_tid)} cdc={ports} sahara={s_ports}"
                if state != last_state:
                    line = f"[{el:6.2f}s] {state}"
                    print(line, flush=True)
                    timeline.write(line + "\n")
                    timeline.flush()
                    last_state = state
                if boot_completed_seen and getattr(main, "_bc_t", None) is None:
                    main._bc_t = el
                if boot_completed_seen and el > getattr(main, "_bc_t", el) + 45:
                    print(f"[OBSERVE] boot_completed confirmed, finishing at {el:.1f}s", flush=True)
                    break
                if s_ports and not sahara_reset_done and el > 10:
                    print(f"[SAHARA] sending Sahara RESET on {s_ports[0]}", flush=True)
                    try:
                        ok = sahara_reset(s_ports[0])
                    except Exception as exc:
                        ok = False
                        print(f"[SAHARA] exception {exc}", flush=True)
                    print(f"[SAHARA] reset sent={ok}", flush=True)
                    timeline.write(f"[{el:6.2f}s] SAHARA_RESET sent={ok}\n")
                    sahara_reset_done = True
                # Native rescue timeout is 120s; expect warm reset to fastboot around 120-135s.
                if fbs and el > 30:
                    if fb_first_seen is None:
                        fb_first_seen = el
                    elif el > fb_first_seen + 3:
                        break
                time.sleep(1.5)
        if not liquid_fb_devices():
            print("[OBSERVE] requesting warm reset via ttyGS0 LQ_REBOOT / ADB", flush=True)
            sent = False
            for port in list(capture.opened.values()):
                try:
                    port.write(b"LQ_REBOOT\r\n")
                    port.flush()
                    sent = True
                except Exception as exc:
                    print(f"[OBSERVE] serial write failed: {exc}", flush=True)
            if not sent:
                for tid, _s, _st in adb_transports():
                    if identify_adb(tid):
                        run([ADB, "-t", str(tid), "reboot", "bootloader"], timeout=10)
                        break
            dl = time.time() + 25
            while time.time() < dl and not liquid_fb_devices():
                time.sleep(1.0)
    finally:
        capture.close()

    pulled = False
    try:
        pulled = pull_ddr_logs_via_rescue(OUT_DIR, run_tag)
    except Exception as exc:
        print(f"[RESCUE-DUMP] exception: {exc}", flush=True)

    lqr = parse_lqr(OUT_DIR / f"{run_tag}_lqr.bin")
    lqr2 = parse_lqr2(OUT_DIR / f"{run_tag}_lqr2.bin")
    lqlog = parse_lqlog(OUT_DIR / f"{run_tag}_lqlog.bin")
    trace = parse_trace(OUT_DIR / f"{run_tag}_usb_tr.bin")
    (OUT_DIR / f"{run_tag}_lqram.txt").write_text(lqr, encoding="utf-8")
    (OUT_DIR / f"{run_tag}_lqr2.txt").write_text(lqr2, encoding="utf-8")
    (OUT_DIR / f"{run_tag}_lqlog.txt").write_text(lqlog, encoding="utf-8")
    (OUT_DIR / f"{run_tag}_usb_trace.txt").write_text(trace, encoding="utf-8")

    best = max([lqr, lqr2, lqlog], key=len)
    timestamps = re.findall(r"\[\s*(\d+\.\d+)\]", best)
    usb_state_lines = [line for line in best.splitlines()
                       if any(k in line for k in ("LQUSBSTATE", "LQUSBPOST", "LQUSBRETRY", "LQUSBv5", "dwc3"))]
    deferred_lines = [line for line in best.splitlines() if "devices_deferred" in line or "LQRESCUE:" in line]
    serial_bytes_path = serial_path.read_bytes() if serial_path.exists() else b""
    result = {
        "candidate": str(image),
        "tag": run_tag,
        "kernel_log_bytes": len(best.encode("utf-8")),
        "lqlog_bytes": len(lqlog.encode("utf-8")),
        "lqr2_bytes": len(lqr2.encode("utf-8")),
        "last_kernel_timestamp_seconds": float(timestamps[-1]) if timestamps else None,
        "usb_cdc_enumerated": cdc_seen,
        "cdc_new_ports": sorted(capture.new_ports_seen),
        "serial_open_events": capture.open_events,
        "serial_payload_bytes": capture.payload_bytes,
        "serial_file_bytes": len(serial_bytes_path),
        "android_first_stage_observed": "init first stage started" in best,
        "android_second_stage_observed": "init second stage started" in best,
        "liquid_adb_observed": liquid_adb_seen,
        "boot_completed_observed": boot_completed_seen,
        "sahara_observed": sahara_seen,
        "panic_observed": "Kernel panic - not syncing" in best,
        "log_capture_completed": pulled,
        "usb_state_excerpt": usb_state_lines[-40:],
        "rescue_lines_excerpt": deferred_lines[-12:],
    }
    (OUT_DIR / f"{run_tag}_result.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("=== RESULT ===\n" + json.dumps(result, indent=2), flush=True)
    print("=== KERNEL TAIL ===\n" + "\n".join(best.splitlines()[-25:]), flush=True)
    if capture.payload_bytes:
        print("=== SERIAL CAPTURE TAIL ===\n" + serial_bytes_path[-4000:].decode("utf-8", "replace"), flush=True)


if __name__ == "__main__":
    main()
