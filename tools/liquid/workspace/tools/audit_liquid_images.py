import argparse
import csv
import hashlib
import lzma
import os
import re
import struct
import subprocess
import tempfile
import zlib
from collections import Counter
from pathlib import Path

from pack_boot import parse_image


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
MIB = 1024 * 1024
IMAGES = (
    (0, 3072, "system-lineage18-liquid.raw.img"),
    (3072, 4096, "userdata-trial.img"),
    (7168, 32, "cache-trial.img"),
)


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def kernel_version(kernel):
    for match in re.finditer(b"\x1f\x8b\x08", kernel):
        try:
            image = zlib.decompressobj(31).decompress(kernel[match.start():], 32 * MIB)
        except zlib.error:
            continue
        version = re.search(rb"Linux version ([^\s\x00]+)", image)
        if version:
            return version.group(1).decode("ascii", "replace")
    return "unknown"


def inspect_raw(path, result):
    with path.open("rb") as stream:
        head = stream.read(4096)
    if head.startswith(b"ANDROID!"):
        header, components = parse_image(path)
        result.update(kind="boot", payload_id=header["id_matches_payload"],
                      kernel=kernel_version(components[0]), page=header["page_size"],
                      ramdisk=header["ramdisk_size"], dt=header["dt_size"])
    elif head[1080:1082] == b"\x53\xef":
        blocks = struct.unpack_from("<I", head, 1028)[0]
        if struct.unpack_from("<I", head, 1120)[0] & 128:
            blocks += struct.unpack_from("<I", head, 1360)[0] << 32
        block_size = 1024 << struct.unpack_from("<I", head, 1048)[0]
        check = subprocess.run(["e2fsck", "-fn", path], capture_output=True, text=True,
                               env={**os.environ, "LC_ALL": "C"})
        result.update(kind="ext", filesystem_bytes=blocks * block_size, fsck=check.returncode,
                      fits=blocks * block_size <= path.stat().st_size,
                      fsck_summary=" ".join(check.stdout.splitlines()[-2:])[:220])
    else:
        result["kind"] = subprocess.check_output(["file", "-b", path], text=True).strip()[:120]


def inventory(directory):
    paths = set(ROOT.rglob("*.img")) | set(ROOT.rglob("*.img.xz"))
    paths.update((OUT / "backup").glob("bak_*.bin"))
    paths.update((OUT / "gpt").rglob("*.bin"))
    paths.update((OUT / "backup").glob("*gpt*.bin"))
    fields = ["path", "bytes", "sha256", "format", "kind", "expanded_bytes",
              "expanded_sha256", "raw_match", "filesystem_bytes", "fits", "fsck",
              "fsck_summary", "payload_id", "kernel", "page", "ramdisk", "dt", "error"]
    results = []
    for path in sorted(paths, key=lambda item: item.stat().st_size):
        size = path.stat().st_size
        row = dict(path=str(path.relative_to(ROOT)), bytes=size, format="raw")
        try:
            row["sha256"] = digest(path)
            with path.open("rb") as stream:
                head = stream.read(28)
            if head.startswith(b"\x3a\xff\x26\xed"):
                block_size, block_count = struct.unpack_from("<II", head, 12)
                expected = block_count * block_size
                require(0 < expected <= 32 * 1024 * MIB, "sparse output size")
                with tempfile.TemporaryDirectory(prefix="liquid-sparse-") as work:
                    raw = Path(work) / "expanded.img"
                    subprocess.run(["simg2img", path, raw], check=True)
                    require(raw.stat().st_size == expected, "sparse length mismatch")
                    row.update(format="sparse", expanded_bytes=expected, expanded_sha256=digest(raw))
                    inspect_raw(raw, row)
            elif path.suffix == ".xz":
                with lzma.open(path) as stream:
                    row.update(format="xz", expanded_sha256=hashlib.file_digest(stream, "sha256").hexdigest())
            else:
                inspect_raw(path, row)
        except (OSError, ValueError, subprocess.CalledProcessError, lzma.LZMAError) as exc:
            row["error"] = str(exc)
        results.append(row)
        if size >= 128 * MIB or "error" in row:
            print(row["path"], row.get("kind"), row.get("fsck"), row.get("error", ""), flush=True)
    raw = {row["sha256"]: row["path"] for row in results if row["format"] == "raw" and "sha256" in row}
    with (directory / "image-inventory.csv").open("w", newline="") as report:
        writer = csv.DictWriter(report, fields)
        writer.writeheader()
        for row in results:
            if "expanded_sha256" in row:
                row["raw_match"] = raw.get(row["expanded_sha256"], "none")
            writer.writerow(row)
    print("files", len(results), "errors", sum("error" in row for row in results))


def compare(directory, system):
    backup = OUT / "backup/liquid-trial"
    with (backup / "manifest.csv").open(encoding="utf-8-sig") as stream:
        entries = list(csv.DictReader(stream))
    scan = (OUT / "liquid-stage-scan.txt").read_text(encoding="utf-8-sig").splitlines()
    scan = [line.strip() for line in scan if line.strip()]
    require(len(scan) == 114 and scan[-1] == "LIQUID_OK", "incomplete original scan")
    require(len(entries) == 113, "incomplete manifest")
    lines = (directory / "pre-stage.txt").read_text(encoding="utf-8-sig").splitlines()
    require("LAYOUT_OK" in lines and lines[-1] == "TRIAL_OK", "incomplete device audit")
    actual = [line.split() for line in lines if line.startswith("BLOCK ")]
    require(len(actual) == len(entries), "incomplete block list")
    zeros = {size: hashlib.sha256(bytes(size * MIB)).hexdigest() for size in (32, 64)}
    counts = Counter()
    output = "trial-comparison.csv" if not system else "candidate-comparison.csv"
    with (directory / output).open("w", newline="") as report:
        writer = csv.writer(report)
        writer.writerow(["offset_mib", "length_mib", "original", "observed", "target", "state"])
        for base, length, name in IMAGES:
            path = system if system and base == 0 else OUT / name
            require(path.stat().st_size == length * MIB, f"size mismatch {path}")
            with path.open("rb") as image:
                for position in range(0, length, 64):
                    offset = base + position
                    index = offset // 64
                    size = min(64, length - position)
                    original = entries[index]["Hash"].lower()
                    require(int(entries[index]["Offset"]) == offset, f"manifest offset {offset}")
                    status = "zero" if original == "zero" else "used"
                    require(scan[index] == f"{offset} {status}", f"scan offset {offset}")
                    if status == "used":
                        chunk = backup / f"{offset}.bin"
                        sidecar = chunk.with_suffix(".bin.sha256").read_text(encoding="utf-8-sig").strip().lower()
                        require(chunk.stat().st_size == size * MIB and digest(chunk) == original == sidecar,
                                f"damaged backup at {offset}")
                    marker, block, observed = actual[index]
                    require(marker == "BLOCK" and int(block) == offset, f"device offset {offset}")
                    data = image.read(size * MIB)
                    require(len(data) == size * MIB, f"short image read at {offset}")
                    target = hashlib.sha256(data).hexdigest()
                    if target == zeros[size]:
                        target = "zero"
                    if observed == target:
                        state = "both" if target == original else "staged"
                    else:
                        state = "original" if observed == original else "unknown"
                    writer.writerow([offset, size, original, observed, target, state])
                    counts[state] += 1
    print("blocks", dict(counts), "total", sum(counts.values()))
    require(not counts["unknown"], "unrecognized blocks, do not write")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["inventory", "compare"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--system", type=Path)
    args = parser.parse_args()
    if args.action == "inventory":
        inventory(args.directory)
    else:
        compare(args.directory, args.system)
