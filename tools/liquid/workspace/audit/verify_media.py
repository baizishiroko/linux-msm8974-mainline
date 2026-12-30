"""Reconcile the LIQUID readback, historical inventory and trial backup offline."""
import argparse
import csv
import hashlib
import re
import struct
from collections import Counter
from pathlib import Path


MIB = 1024 * 1024
WORK = Path(__file__).resolve().parents[1]


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def lines(path):
    return [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_sparse(path):
    with path.open("rb") as stream:
        magic, version, minor, head, chunk, size, blocks, count, checksum = struct.unpack(
            "<I4H4I", stream.read(28))
        check(magic == 0xed26ff3a and version == 1 and head >= 28 and chunk >= 12,
              "bad sparse header")
        check(0 < count <= path.stat().st_size // chunk and size % 4 == 0 and size > 0,
              "invalid sparse geometry")
        stream.seek(head)
        seen = 0
        for index in range(count):
            kind, reserved, units, total = struct.unpack("<HHII", stream.read(12))
            expected = {0xcac1: units * size, 0xcac2: 4, 0xcac3: 0, 0xcac4: 4}
            check(kind in expected and total == chunk + expected[kind], f"chunk {index} length")
            check(kind != 0xcac4 or units == 0, f"chunk {index} crc size")
            seen += units
            stream.seek(total - 12, 1)
        check(seen == blocks, f"blocks {seen}/{blocks}")
        check(stream.tell() == path.stat().st_size, f"end {stream.tell()}/{path.stat().st_size}")
        return f"{blocks * size} bytes, {count} chunks"


def report(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(columns)
        counts = Counter()
        for row in rows:
            writer.writerow(row)
            output.flush()
            counts[row[-1]] += 1
    print(path.name, dict(counts), flush=True)
    return counts


def trial_rows(find, snapshot):
    manifest = records(find("out/backup/liquid-trial/manifest.csv"))
    scan = lines(find("out/liquid-stage-scan.txt"))
    observations = lines(find(snapshot / "pre-stage.txt"))
    comparison = records(find(snapshot / "trial-comparison.csv"))
    blocks = [line.split() for line in observations if line.startswith("BLOCK ")]
    check(len(manifest) == len(comparison) == len(blocks) == 113, "incomplete trial")
    check(len(scan) == 114 and scan[-1] == "LIQUID_OK", "incomplete zero scan")
    check("LAYOUT_OK" in observations and observations[-1] == "TRIAL_OK", "incomplete capture")
    parts = [(0, 3072, "system-lineage18-liquid.raw.img"),
             (3072, 4096, "userdata-trial.img"), (7168, 32, "cache-trial.img")]
    zeros = {length: hashlib.sha256(bytes(length * MIB)).hexdigest() for length in (64, 32)}
    for base, length, name in parts:
        target = find("out/" + name)
        check(target.stat().st_size == length * MIB, name)
        with target.open("rb") as image:
            for position in range(0, length, 64):
                offset = base + position
                index = offset // 64
                size = min(64, length - position)
                original = manifest[index]["Hash"].lower()
                check(int(manifest[index]["Offset"]) == offset, f"manifest {offset}")
                status = "zero" if original == "zero" else "used"
                check(scan[index] == f"{offset} {status}", f"scan {offset}")
                if status == "used":
                    chunk = find(f"out/backup/liquid-trial/{offset}.bin")
                    sidecar = lines(find(f"out/backup/liquid-trial/{offset}.bin.sha256"))
                    check(len(sidecar) == 1 and chunk.stat().st_size == size * MIB and
                          sha(chunk) == original == sidecar[0].lower(), f"backup {offset}")
                marker, address, observed = blocks[index]
                check(marker == "BLOCK" and int(address) == offset, f"capture {offset}")
                data = image.read(size * MIB)
                check(len(data) == size * MIB, f"trial read {offset}")
                desired = hashlib.sha256(data).hexdigest()
                if desired == zeros[size]:
                    desired = "zero"
                if observed == desired:
                    state = "both" if desired == original else "staged"
                else:
                    state = "original" if observed == original else "unknown"
                row = (offset, size, original, observed, desired, state)
                previous = comparison[index]
                check(tuple(map(str, row)) == tuple(previous[key] for key in
                      ("offset_mib", "length_mib", "original", "observed", "target", "state")),
                      f"capture disagreement {offset}")
                yield row


def partition_rows(find, snapshot):
    capture = lines(find(snapshot / "pre-stage.txt"))
    geometry = {int(device.removeprefix("mmcblk0p")): (int(start), int(length))
                for device, start, length in (line.split() for line in lines(find(snapshot / "sectors.txt")))}
    partitions = [line.split()[1:5] for line in capture if line.startswith("PART ")]
    checksums = {int(device.split("mmcblk0p")[1]): digest for digest, device in
                 (line.split() for line in lines(find(snapshot / "partition-md5.txt")))}
    backup = snapshot / "stock-readback"
    entries = records(find(backup / "verified.csv"))
    verified = {int(row["partition"]): row for row in entries}
    check(len(entries) == 18 and set(verified) == set(checksums) == set(range(1, 20)) - {13},
          "readback manifest")
    check(len(partitions) == len(geometry) == 19, "partition count")
    last = 34
    for number, (part, name, start, count) in enumerate(partitions, 1):
        start, count = int(start), int(count)
        check(number == int(part) and geometry[number] == (start, count), f"sysfs {part}")
        check(start >= last and count > 0 and start + count <= 61071327, f"bounds {part}")
        last = start + count
        if number == 13:
            check((start, count) == (7208960, 53695437) and count > (2048 + 7200) * 2048, "userdata")
            yield number, name, start, count, "", "trial range only"
            continue
        record = verified[number]
        check(record["file"] == f"p{number:02}-{name}.bin", name)
        path = find(backup / record["file"])
        check(path.stat().st_size == int(record["bytes"]) == count * 512, name)
        checksum = hashlib.md5()
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while data := stream.read(2 * MIB):
                digest.update(data)
                checksum.update(data)
        check(digest.hexdigest() == record["sha256"] and
              checksum.hexdigest() == record["device_md5"] == checksums[number], name)
        yield number, name, start, count, digest.hexdigest(), "verified"


def inventory_rows(find, snapshot):
    inventory = records(find(snapshot / "image-inventory.csv"))
    check(len(inventory) == len({row["path"] for row in inventory}) == 123, "inventory count")
    for entry in inventory:
        relative = entry["path"]
        details = ""
        digest = ""
        try:
            path = find(relative)
            check(path.stat().st_size == int(entry["bytes"]), "size")
            digest = sha(path)
            check(digest == entry["sha256"], "sha256")
            with path.open("rb") as stream:
                if stream.read(4) == b"\x3a\xff\x26\xed":
                    details = inspect_sparse(path)
            if entry["error"] or entry["fsck"] not in ("", "0") or entry["payload_id"] == "False":
                state = "hash ok, inspect"
            else:
                state = "hash ok"
        except (ValueError, OSError, struct.error) as error:
            details = str(error)
            state = "error"
        yield relative, entry["bytes"], digest, entry["fsck"], details, state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--other", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    options = parser.parse_args()
    roots = (WORK, options.other.resolve())

    def find(relative):
        for root in roots:
            path = (root / relative).resolve()
            check(path.is_relative_to(root), "unexpected location")
            if path.is_file():
                return path
        raise FileNotFoundError(str(relative))

    reports = options.reports.resolve()
    check(reports.is_relative_to(WORK / "audit"), "report directory")
    reports.mkdir(parents=True, exist_ok=False)
    partitions = report(reports / "partitions.csv", ("id", "name", "start", "sectors", "sha256", "state"),
                        partition_rows(find, options.snapshot))
    trial = report(reports / "trial.csv", ("offset_mib", "length_mib", "original", "observed", "target", "state"),
                   trial_rows(find, options.snapshot))
    images = report(reports / "images.csv", ("path", "bytes", "sha256", "fsck", "sparse_or_issue", "state"),
                    inventory_rows(find, options.snapshot))
    check(partitions["verified"] == 18 and not trial["unknown"] and not images["error"], "inspect reports")
    print("Historical integrity checks only. Deployment is not approved.")


if __name__ == "__main__":
    main()
