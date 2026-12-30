"""Read-only trial planner. Never opens an ADB connection or any file for writing."""
import argparse
import csv
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
SNAP = OUT / "liquid-audit-20261228-0042"
MIB = 1 << 20
COUNT = 113
TOTAL = 7200
IMAGES = (("system-lineage18-liquid.raw.img", 3072),
          ("userdata-trial.img", 4096), ("cache-trial.img", 32))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def lines(path):
    return [s.strip() for s in path.read_text(encoding="utf-8-sig").splitlines() if s.strip()]


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def shape(i):
    require(0 <= i < COUNT, "invalid block index")
    offset = 64 * i
    return offset, min(64, TOTAL - offset)


def check_blocks(values):
    require(len(values) == COUNT, "incomplete sequence")
    for i, (offset, length, value) in enumerate(values):
        require((offset, length) == shape(i), f"geometry {i}")
        require(re.fullmatch(r"zero|[0-9a-f]{64}", value) is not None, f"digest {i}")
    return [v[2] for v in values]


def observed(capture):
    ref = lines(SNAP / "pre-stage.txt")
    live = lines(capture)
    require(len(ref) == len(live) == 145 and live[:31] == ref[:31] and
            live[30] == "LAYOUT_OK" and live[-1] == "TRIAL_OK", "layout or trailer")
    result = []
    for i, s in enumerate(live[31:-1]):
        tag, off, digest = s.split()
        require(tag == "BLOCK" and off == str(i * 64), f"capture {i}")
        result.append((int(off), shape(i)[1], digest))
    return check_blocks(result)


def targets(directory):
    zeros = {n: hashlib.sha256(bytes(n * MIB)).hexdigest() for n in (32, 64)}
    result = []
    for name, size in IMAGES:
        p = directory / name
        require(p.is_file() and p.stat().st_size == size * MIB, name)
        with p.open("rb") as f:
            for _ in range(0, size, 64):
                off, count = shape(len(result))
                data = f.read(count * MIB)
                require(len(data) == count * MIB, f"short read {off}")
                digest = hashlib.sha256(data).hexdigest()
                result.append((off, count, "zero" if digest == zeros[count] else digest))
            require(not f.read(1), "unexpected image tail")
    return check_blocks(result)


def original():
    d = OUT / "backup/liquid-trial"
    scan = lines(OUT / "liquid-stage-scan.txt")
    require(len(scan) == COUNT + 1 and scan[-1] == "LIQUID_OK", "scan incomplete")
    result = []
    for i, entry in enumerate(rows(d / "manifest.csv")):
        off, count = shape(i)
        val = entry["Hash"].lower()
        require(entry["Offset"] == str(off), "manifest offset")
        kind = "zero" if val == "zero" else "used"
        require(scan[i] == f"{off} {kind}", "manifest and scan disagree")
        if kind == "used":
            p = d / f"{off}.bin"
            require(p.stat().st_size == count * MIB, "backup length")
            checkfile = lines(d / f"{off}.bin.sha256")
            require(len(checkfile) == 1 and checkfile[0].lower() == val, "sidecar")
            with p.open("rb") as f:
                require(hashlib.file_digest(f, "sha256").hexdigest() == val, f"backup {off}")
        result.append((off, count, val))
    return check_blocks(result)


def schedule(live, base, old, new, restore=False):
    require(all(len(v) == COUNT for v in (live, base, old, new)), "incomplete comparison")
    plan = []
    for i, (now, before, prev, goal) in enumerate(zip(live, base, old, new)):
        require(now in (before, prev, goal), f"unrecognized content at {i * 64} MiB")
        dest = before if restore else goal
        if now != dest:
            plan.append((*shape(i), now, dest))
    return plan


def replay(live, plan):
    state = live.copy()
    last = -1
    for off, size, expect, dest in plan:
        i = off // 64
        require(shape(i) == (off, size) and off > last and off + size <= TOTAL, "bounds/order")
        require(state[i] == expect, "changed since planning")
        state[i] = dest
        last = off
    return state


def audit(capture, directory):
    live = observed(capture)
    prior = rows(SNAP / "trial-comparison.csv")
    def column(name):
        return check_blocks([(int(e["offset_mib"]), int(e["length_mib"]), e[name]) for e in prior])
    base = original()
    require(base == column("original") and observed(SNAP / "pre-stage.txt") == column("observed"),
            "historical snapshot mismatch")
    old, new = column("target"), targets(directory)
    stage = schedule(live, base, old, new)
    restore = schedule(live, base, old, new, True)
    require(replay(live, restore) == base, "restore simulation")
    for n in range(len(stage) + 1):
        at = replay(live, stage[:n])
        require(replay(at, schedule(at, base, old, new)) == new, "resume")
        require(replay(at, schedule(at, base, old, new, True)) == base, "rollback")
    print("Read-only plan. Verified blocks", len(live), "stage", len(stage), "restore", len(restore),
          "resume/rollback points", len(stage) + 1, "old vs new", sum(a != b for a,b in zip(old,new)))
    for action, plan in (("stage", stage), ("restore", restore)):
        print(action, "MiB by region", {
            name: sum(n for off, n, _, _ in plan if start <= off < start + length)
            for start, (name, length) in zip((0, 3072, 7168), IMAGES)})


def selftest():
    def abstract(label):
        return [hashlib.sha256(f"{label}{i}".encode()).hexdigest() for i in range(COUNT)]
    base, old, new = map(abstract, ("base", "old", "new"))
    live = old[:22] + new[22:64] + base[64:]
    stage = schedule(live, base, old, new)
    require(replay(live, stage) == new and stage[-1][:2] == (7168, 32), "final boundary")
    for n in range(len(stage) + 1):
        partial = replay(live, stage[:n])
        require(replay(partial, schedule(partial, base, old, new)) == new, "resume")
        require(replay(partial, schedule(partial, base, old, new, True)) == base, "recover")
    for test in (lambda: schedule(live[:-1], base, old, new),
                 lambda: schedule(["zero"] + live[1:], base, old, new),
                 lambda: schedule(["zero"] + live[1:], base, old, new, True),
                 lambda: replay(live, [(-64, 64, live[0], new[0])]),
                 lambda: replay(live, [(7168, 64, live[-1], new[-1])]),
                 lambda: replay(live, [(7200, 32, live[-1], new[-1])]),
                 lambda: replay(live, [stage[0], stage[0]]),
                 lambda: replay(new, stage)):
        try:
            test()
        except ValueError:
            continue
        raise RuntimeError("accepted invalid input")
    print("Synthetic plan tests passed. Eight rejection cases and all interruption points.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--images", type=Path, default=OUT)
    args = parser.parse_args()
    selftest()
    if args.capture:
        audit(args.capture, args.images)
