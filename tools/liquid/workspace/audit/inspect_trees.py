"""Compare packed LIQUID device trees, without opening a device."""
import argparse
import csv
import hashlib
import json
import lzma
import struct
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from pack_boot import parse_image


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_boot(path):
    header, (kernel, ramdisk, second, tree, tail) = parse_image(path)
    require(header["id_matches_payload"] and header["image_size"] == 16 * 1024**2, path)
    require(header["page_size"] == 2048 and not second, path)
    require(header["kernel_addr"] + len(kernel) <= header["tags_addr"], "kernel overlaps tags")
    result = {key: header[key] for key in ("image_size", "page_size", "kernel_addr",
              "ramdisk_addr", "tags_addr", "id_matches_payload")}
    result.update(sha256=digest(path.read_bytes()), kernel=digest(kernel), ramdisk=digest(ramdisk),
                  dt=digest(tree), tail_nonzero=sum(value != 0 for value in tail))
    return result, tree, ramdisk, header["cmdline"]


def unpack_qcdt(name, data, writer):
    magic, version, word = struct.unpack_from("<4sII", data)
    require((magic, version) == (b"QCDT", 2), name)
    candidates = []
    entries = 0
    first_payload = len(data)
    while 12 + (entries + 1) * 24 <= first_payload:
        start = 12 + entries * 24
        chip, variant, board, revision, offset, size = struct.unpack_from("<6I", data, start)
        if not any((chip, variant, board, revision, offset, size)):
            break
        if not (start + 24 <= offset and offset + size <= len(data) and size >= 40
                and data[offset:offset + 4] == b"\xd0\x0d\xfe\xed"):
            break
        first_payload = min(first_payload, offset)
        length = struct.unpack_from(">I", data, offset + 4)[0]
        require(40 <= length <= size, f"{name} DTB bounds")
        dtb = data[offset:offset + length]
        writer.writerow((name, entries, chip, variant, board, hex(revision), offset, size, length, digest(dtb)))
        if (chip, variant, board, revision) == (126, 9, 0, 0x20000):
            candidates.append(dtb)
        entries += 1
    require(len(candidates) == 1, f"{name} LIQUID 2.0 entry")
    return candidates[0], {"word3": word, "contiguous_records": entries,
                           "remaining_header_nonzero": any(data[12 + entries * 24:first_payload]),
                           "selected_sha256": digest(candidates[0])}


def decode(dtb):
    header = struct.unpack_from(">10I", dtb)
    cursor, string_table = header[2:4]
    depth = []
    nodes = {}
    while cursor < header[2] + header[9]:
        token = struct.unpack_from(">I", dtb, cursor)[0]
        cursor += 4
        if token == 1:
            end = dtb.index(0, cursor)
            depth.append(dtb[cursor:end].decode())
            cursor = (end + 4) & ~3
            path = "/".join(depth) or "/"
            require(path not in nodes, path)
            nodes[path] = {}
        elif token == 2:
            depth.pop()
        elif token == 3:
            size, index = struct.unpack_from(">II", dtb, cursor)
            cursor += 8
            start = string_table + index
            key = dtb[start:dtb.index(0, start)].decode()
            properties = nodes["/".join(depth) or "/"]
            require(key not in properties, key)
            properties[key] = dtb[cursor:cursor + size]
            cursor = (cursor + size + 3) & ~3
        elif token == 9:
            require(not depth, "unterminated FDT node")
            return nodes
        elif token != 4:
            raise ValueError(f"unknown FDT token {token}")
    raise ValueError("no FDT end")


def strings(value):
    return "|".join(item.decode("ascii", "replace") for item in value.split(b"\0") if item)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("reports", type=Path)
    parser.add_argument("--stock", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--guarded", type=Path, required=True)
    args = parser.parse_args()
    out = args.reports.resolve()
    require(out.is_relative_to(ROOT / "audit"), "report directory")
    out.mkdir(exist_ok=False)
    stock, stock_dt, _, _ = read_boot(args.stock)
    candidate, proposed, ramdisk, cmdline = read_boot(args.guarded)
    require(cmdline.split().count("androidboot.liquid_trial=1") == 1, "trial command line")
    archive = lzma.decompress(ramdisk)
    init = subprocess.run(["cpio", "-i", "--to-stdout", "init"], input=archive,
                          check=True, capture_output=True).stdout
    require(init[:5] == b"\x7fELF\x01" and struct.unpack_from("<H", init, 18)[0] == 40, "first init")
    candidate["first_stage_init"] = digest(init)
    summary = {"stock": stock, "baseline": {}, "guarded": candidate}
    trees = {}
    with (out / "qcdt.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("source", "index", "chip", "variant", "board", "rev", "offset", "slot", "bytes", "sha256"))
        for name, data in (("stock", stock_dt), ("baseline", args.baseline.read_bytes()), ("guarded", proposed)):
            dtb, details = unpack_qcdt(name, data, writer)
            if name != "baseline":
                info = summary[name]
                require(info["tags_addr"] + len(dtb) <= info["ramdisk_addr"], "selected DTB overlaps ramdisk")
            validation = subprocess.run(["dtc", "-I", "dtb", "-O", "dts", "-o", "/dev/null", "-"],
                                        input=dtb, capture_output=True, check=True)
            warnings = validation.stderr.decode(errors="replace").splitlines()
            (out / (name + "-dtc.log")).write_text("\n".join(warnings) + "\n")
            nodes = decode(dtb)
            trees[name] = nodes
            identifiers = nodes["/"]["qcom,msm-id"]
            require((126, 9, 0x20000) in struct.iter_unpack(">III", identifiers), name)
            summary[name].update(details, nodes=len(nodes), model=strings(nodes["/"]["model"]),
                                 properties=sum(map(len, nodes.values())),
                                 warnings=sum("Warning (" in line for line in warnings))
    stock, baseline, guarded = trees.values()
    changes = sorted(path for path in set(baseline) | set(guarded) if baseline.get(path) != guarded.get(path))
    summary["baseline_to_guarded"] = changes
    summary["stock_to_guarded_changes"] = sum(stock.get(path) != guarded.get(path)
                                                for path in set(stock) | set(guarded))
    with (out / "nodes.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("path", "guarded_compatible", "local_status", "stock_diff", "baseline_diff", "properties"))
        for path in sorted(set(stock) | set(baseline) | set(guarded)):
            properties = guarded.get(path, {})
            def changed_keys(tree):
                if path not in tree:
                    return "[added]"
                if path not in guarded:
                    return "[absent]"
                return "|".join(sorted(key for key in set(properties) | set(tree[path])
                                       if properties.get(key) != tree[path].get(key)))
            writer.writerow((path, strings(properties.get("compatible", b"")),
                             strings(properties.get("status", b"default")) if path in guarded else "absent",
                             changed_keys(stock), changed_keys(baseline), len(properties)))
    table = "/firmware/android/fstab/system"
    summary["system_mount"] = {key: strings(value) for key, value in guarded[table].items()}
    (out / "boot.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    require(changes == ["/firmware", "/firmware/android", "/firmware/android/fstab", table],
            "unexpected changes vs display baseline")
    require(summary["system_mount"]["dev"] == "/dev/block/platform/msm_sdcc.1/by-name/system" and
            summary["system_mount"]["type"] == "ext4" and
            "ro" in summary["system_mount"]["mnt_flags"].split(","), "first-stage system mount")


if __name__ == "__main__":
    main()
