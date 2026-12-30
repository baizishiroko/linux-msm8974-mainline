#!/usr/bin/env python3
"""Persistent LIQUID auto-flash-and-log daemon: runs native-r3 on verified LIQUID fastboot."""
import sys
import time
import subprocess
from pathlib import Path

ROOT = Path(r"G:\msm8974")
sys.path.insert(0, str(ROOT / "tools/upgrade612"))
from liquid_target import ADB, FB, run, adb_transports, identify_adb  # noqa: E402

OUT = ROOT / "out/upgrade-612-physical-03"
LOG = OUT / "auto_test_loop.log"
MAX_ROUNDS = 3


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def liquid_fb_serial():
    _, out = run([FB, "devices"], timeout=8)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == "fastboot":
            _, prod = run([FB, "-s", parts[0], "getvar", "product"], timeout=5)
            low = prod.lower()
            if "msm8974" in low or "liquid" in low:
                return parts[0]
    return None


def main():
    t0 = time.time()
    limit = 7200.0
    rounds_done = 0
    last_boot_sent_time = 0.0

    log(f"=== auto_test_loop started, pid={__import__('os').getpid()}, max_rounds={MAX_ROUNDS}, timeout=2h ===")
    while time.time() - t0 < limit and rounds_done < MAX_ROUNDS:
        # Check if our dump-rescue is currently online -> ask it to reboot to fastboot so we can test
        for tid, serial_no, state in adb_transports():
            if identify_adb(tid):
                tmp = ROOT / "out/tmpcheck" / f"auto_id_{tid}.txt"
                run([ADB, "-t", str(tid), "pull", "/dev/lq_id.txt", str(tmp)], timeout=8)
                if tmp.exists() and "Liquid" in tmp.read_text(encoding="utf-8", errors="replace"):
                    log(f"Found LIQUID dump-rescue tid={tid}; rebooting to bootloader")
                    run([ADB, "-t", str(tid), "reboot", "bootloader"], timeout=10)
                    time.sleep(3)

        fser = liquid_fb_serial()
        if fser and time.time() - last_boot_sent_time > 20:
            rounds_done += 1
            last_boot_sent_time = time.time()
            run_no = rounds_done
            log(f"Detected verified LIQUID fastboot! Starting native-r3 run {run_no}")
            env = dict(__import__("os").environ, PYTHONUNBUFFERED="1")
            cmd = [sys.executable, "-B", str(ROOT / "tools/upgrade612/test_native.py"),
                   "native-r3", "--run", str(run_no)]
            with (OUT / f"auto_test_run{run_no}_stdout.log").open("w", encoding="utf-8") as outf:
                rc = subprocess.run(cmd, stdout=outf, stderr=subprocess.STDOUT, env=env).returncode
            res_file = OUT / f"native-r3_run{run_no}_result.json"
            log(f"Round {run_no} finished rc={rc}; result json exists={res_file.exists()}")
            # Cooldown so user can unplug or bootloader can settle
            time.sleep(15)
            continue

        time.sleep(2.0)
    log(f"=== auto_test_loop exiting after {time.time()-t0:.0f}s, rounds_done={rounds_done} ===")


if __name__ == "__main__":
    main()
