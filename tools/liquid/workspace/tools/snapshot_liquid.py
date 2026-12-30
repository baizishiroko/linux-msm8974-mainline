import argparse
import csv
import hashlib
import re
import subprocess
import tempfile
import zlib
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def read_partition(serial, number, size, expected, path):
    device = f"/dev/block/mmcblk0p{number}"
    require(1 <= number <= 19 and number != 13, device)
    require(0 < size <= 3 * 1024**3 and size % 512 == 0, "partition size")
    block_size = 65536 if not size % 65536 else 512
    command = f"su 0 dd if={device} bs={block_size} count={size // block_size} 2>/dev/null | gzip -c"
    decoder = zlib.decompressobj(31)
    content_hash = hashlib.sha256()
    transport_hash = hashlib.md5()
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.stem, suffix=".partial", delete=False) as output:
        temporary = Path(output.name)
        with subprocess.Popen(["adb.exe", "-s", serial, "shell", command], stdout=subprocess.PIPE) as reader:
            try:
                pending = b""
                while chunk := reader.stdout.read(1024 * 1024):
                    data = pending + chunk
                    boundary = len(data) - min(2, len(data) - len(data.rstrip(b"\r")))
                    pending = data[boundary:]
                    decoded = decoder.decompress(data[:boundary].replace(b"\r\r\n", b"\n"))
                    output.write(decoded)
                    content_hash.update(decoded)
                    transport_hash.update(decoded)
                    require(output.tell() <= size, f"unexpected transfer length {device}")
                tail = decoder.decompress(pending) + decoder.flush()
                require(decoder.eof and not decoder.unused_data, f"invalid gzip stream {device}")
                output.write(tail)
                content_hash.update(tail)
                transport_hash.update(tail)
                require(reader.wait(timeout=20) == 0 and output.tell() == size, f"incomplete {device}")
            finally:
                if reader.poll() is None:
                    reader.kill()
    require(transport_hash.hexdigest() == expected, f"device checksum mismatch {device}")
    temporary.rename(path)
    return content_hash.hexdigest()


def main(directory, serial):
    target = subprocess.check_output(["adb.exe", "-s", serial, "shell",
                                      "getprop ro.product.device; cat /sys/devices/soc0/hw_platform; getprop ro.build.version.release"])
    require(target.split() == [b"msm8974", b"Liquid", b"4.3"], "unexpected device")
    layout = (directory / "pre-stage.txt").read_text()
    require("LAYOUT_OK" in layout and "TRIAL_OK" in layout, "missing layout audit")
    hashes = (directory / "partition-md5.txt").read_text()
    checksums = {int(number): checksum for checksum, number in
                 re.findall(r"([a-f0-9]{32})\s+/dev/block/mmcblk0p(\d+)", hashes)}
    parts = {int(number): (name, int(size) * 512) for number, name, size in
             re.findall(r"^PART (\d+) (\w+) \d+ (\d+)", layout, re.M)}
    require(set(parts) == set(range(1, 20)) and set(checksums) == set(parts) - {13}, "incomplete baseline")
    destination = directory / "stock-readback"
    destination.mkdir(exist_ok=True)
    with (destination / "verified.csv").open("a", newline="") as report:
        writer = csv.writer(report)
        if not report.tell():
            writer.writerow(["partition", "file", "bytes", "device_md5", "sha256"])
        for number in [7, 16, 14, 15, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 17, 18, 19, 12]:
            name, size = parts[number]
            path = destination / f"p{number:02}-{name}.bin"
            if path.exists():
                with path.open("rb") as stream:
                    require(path.stat().st_size == size and hashlib.file_digest(stream, "md5").hexdigest()
                            == checksums[number], f"existing file mismatch {name}")
                continue
            print("Reading", name, size, flush=True)
            result = read_partition(serial, number, size, checksums[number], path)
            writer.writerow([number, path.name, size, checksums[number], result])
            report.flush()
            print("Verified", name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--serial", required=True)
    args = parser.parse_args()
    main(args.directory, args.serial)
