#!/usr/bin/env python3
"""Pack, unpack, and round-trip legacy Android boot images with appended DT data."""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tempfile
from pathlib import Path


MAGIC = b"ANDROID!"
HEADER = struct.Struct("<8s10I16s512s32s")
DEFAULT_SAMPLE_PATHS = (
    Path("/mnt/h/msm8974-dump/raw/boot.img"),
    Path("H:/msm8974-dump/raw/boot.img"),
)


def align(value: int, page_size: int) -> int:
    return (value + page_size - 1) // page_size * page_size


def encode_text(value: str, field_size: int, field_name: str) -> bytes:
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{field_name} must contain only ASCII characters") from exc
    if b"\0" in encoded:
        raise ValueError(f"{field_name} cannot contain NUL bytes")
    if len(encoded) > field_size:
        raise ValueError(f"{field_name} is longer than its {field_size}-byte header field")
    return encoded.ljust(field_size, b"\0")


def image_identifier(components: tuple[bytes, ...]) -> bytes:
    digest = hashlib.sha1()
    for component in components:
        digest.update(component)
        digest.update(struct.pack("<I", len(component)))
    checksum = digest.digest()
    return checksum + bytes(32 - len(checksum))


def parse_image(image_path: Path) -> tuple[dict, tuple[bytes, bytes, bytes, bytes, bytes]]:
    image = image_path.read_bytes()
    if len(image) < HEADER.size:
        raise ValueError(f"image is shorter than the {HEADER.size}-byte legacy header")

    fields = HEADER.unpack_from(image)
    if fields[0] != MAGIC:
        raise ValueError(f"invalid boot image magic {fields[0]!r}")

    (
        kernel_size,
        kernel_addr,
        ramdisk_size,
        ramdisk_addr,
        second_size,
        second_addr,
        tags_addr,
        page_size,
        dt_size,
        unused,
    ) = fields[1:11]
    if page_size < HEADER.size:
        raise ValueError(f"page_size {page_size} is smaller than the header")

    kernel_offset = page_size
    ramdisk_offset = align(kernel_offset + kernel_size, page_size)
    second_offset = align(ramdisk_offset + ramdisk_size, page_size)
    dt_offset = align(second_offset + second_size, page_size)
    ranges = {
        "kernel": (kernel_offset, kernel_size),
        "ramdisk": (ramdisk_offset, ramdisk_size),
        "second": (second_offset, second_size),
        "dt": (dt_offset, dt_size),
    }
    for name, (offset, size) in ranges.items():
        if offset + size > len(image):
            raise ValueError(
                f"{name} extends beyond image: offset={offset} size={size} image={len(image)}"
            )

    kernel = image[kernel_offset : kernel_offset + kernel_size]
    ramdisk = image[ramdisk_offset : ramdisk_offset + ramdisk_size]
    second = image[second_offset : second_offset + second_size]
    dt = image[dt_offset : dt_offset + dt_size]
    tail_offset = dt_offset + dt_size
    tail = image[tail_offset:]
    header_id = fields[13]
    result = {
        "image": str(image_path),
        "image_size": len(image),
        "header_size": HEADER.size,
        "magic": MAGIC.decode("ascii"),
        "kernel_size": kernel_size,
        "kernel_addr": kernel_addr,
        "ramdisk_size": ramdisk_size,
        "ramdisk_addr": ramdisk_addr,
        "second_size": second_size,
        "second_addr": second_addr,
        "tags_addr": tags_addr,
        "page_size": page_size,
        "dt_size": dt_size,
        "unused": unused,
        "board_name": fields[11].split(b"\0", 1)[0].decode("ascii", "replace"),
        "cmdline": fields[12].split(b"\0", 1)[0].decode("ascii", "replace"),
        "id": header_id.hex(),
        "id_matches_payload": header_id == image_identifier((kernel, ramdisk, second, dt)),
        "offsets": {
            "kernel": kernel_offset,
            "ramdisk": ramdisk_offset,
            "second": second_offset,
            "dt": dt_offset,
            "tail": tail_offset,
        },
        "tail_size": len(tail),
    }
    return result, (kernel, ramdisk, second, dt, tail)


def unpack_image(image_path: Path, output_dir: Path) -> dict:
    result, components = parse_image(image_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    component_names = ("kernel.bin", "ramdisk.img", "second.bin", "dt.img", "tail.bin")
    for name, data in zip(component_names, components):
        (output_dir / name).write_bytes(data)
    result["files"] = {
        "kernel": str(output_dir / component_names[0]),
        "ramdisk": str(output_dir / component_names[1]),
        "second": str(output_dir / component_names[2]),
        "dt": str(output_dir / component_names[3]),
        "tail": str(output_dir / component_names[4]),
    }
    (output_dir / "header.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return result


def pack_image(
    *,
    kernel_path: Path,
    ramdisk_path: Path,
    dt_path: Path,
    output_path: Path,
    cmdline: str,
    kernel_addr: int,
    ramdisk_addr: int,
    tags_addr: int,
    page_size: int,
    second_path: Path | None = None,
    second_addr: int = 0xF00000,
    board_name: str = "",
    unused: int = 0,
    tail_path: Path | None = None,
    image_size: int | None = None,
) -> dict:
    if page_size < HEADER.size:
        raise ValueError(f"page_size must be at least {HEADER.size}")
    if page_size > 0xFFFFFFFF:
        raise ValueError("page_size exceeds the 32-bit boot header field")

    kernel = kernel_path.read_bytes()
    ramdisk = ramdisk_path.read_bytes()
    second = second_path.read_bytes() if second_path else b""
    dt = dt_path.read_bytes()
    tail = tail_path.read_bytes() if tail_path else b""
    for field_name, value in (
        ("kernel_addr", kernel_addr),
        ("ramdisk_addr", ramdisk_addr),
        ("second_addr", second_addr),
        ("tags_addr", tags_addr),
        ("unused", unused),
    ):
        if not 0 <= value <= 0xFFFFFFFF:
            raise ValueError(f"{field_name} does not fit the 32-bit boot header field")
    for field_name, data in (("kernel", kernel), ("ramdisk", ramdisk), ("second", second), ("dt", dt)):
        if len(data) > 0xFFFFFFFF:
            raise ValueError(f"{field_name} exceeds the 32-bit boot header size field")

    identifier = image_identifier((kernel, ramdisk, second, dt))
    header = HEADER.pack(
        MAGIC,
        len(kernel),
        kernel_addr,
        len(ramdisk),
        ramdisk_addr,
        len(second),
        second_addr,
        tags_addr,
        page_size,
        len(dt),
        unused,
        encode_text(board_name, 16, "board_name"),
        encode_text(cmdline, 512, "cmdline"),
        identifier,
    )

    image = bytearray(page_size)
    image[: HEADER.size] = header
    image.extend(kernel)
    image.extend(bytes(align(len(image), page_size) - len(image)))
    image.extend(ramdisk)
    image.extend(bytes(align(len(image), page_size) - len(image)))
    image.extend(second)
    image.extend(bytes(align(len(image), page_size) - len(image)))
    image.extend(dt)
    image.extend(tail)
    if image_size is not None:
        if image_size < len(image):
            raise ValueError(
                f"image_size {image_size} is smaller than required output {len(image)}"
            )
        image.extend(bytes(image_size - len(image)))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(image)
    return {
        "output": str(output_path),
        "image_size": len(image),
        "kernel_size": len(kernel),
        "ramdisk_size": len(ramdisk),
        "second_size": len(second),
        "dt_size": len(dt),
        "id": identifier.hex(),
    }


def sample_path() -> Path:
    for candidate in DEFAULT_SAMPLE_PATHS:
        if candidate.is_file():
            return candidate
    return DEFAULT_SAMPLE_PATHS[0]


def selftest(image_path: Path) -> int:
    if not image_path.is_file():
        raise ValueError(f"sample image does not exist: {image_path}")
    with tempfile.TemporaryDirectory(prefix="pack-boot-selftest-") as temporary_dir:
        root = Path(temporary_dir)
        unpack_dir = root / "unpacked"
        metadata = unpack_image(image_path, unpack_dir)
        packed_path = root / "repacked-boot.img"
        files = metadata["files"]
        pack_image(
            kernel_path=Path(files["kernel"]),
            ramdisk_path=Path(files["ramdisk"]),
            second_path=Path(files["second"]),
            dt_path=Path(files["dt"]),
            tail_path=Path(files["tail"]),
            output_path=packed_path,
            cmdline=metadata["cmdline"],
            kernel_addr=metadata["kernel_addr"],
            ramdisk_addr=metadata["ramdisk_addr"],
            second_addr=metadata["second_addr"],
            tags_addr=metadata["tags_addr"],
            page_size=metadata["page_size"],
            board_name=metadata["board_name"],
            unused=metadata["unused"],
            image_size=metadata["image_size"],
        )
        original = image_path.read_bytes()
        rebuilt = packed_path.read_bytes()
        if original == rebuilt:
            print(
                f"SELFTEST OK: byte-for-byte identical ({len(original)} bytes), "
                f"payload id matches={metadata['id_matches_payload']}"
            )
            return 0

        common_size = min(len(original), len(rebuilt))
        first_difference = next(
            (offset for offset in range(common_size) if original[offset] != rebuilt[offset]),
            None,
        )
        if first_difference is None:
            print(
                f"SELFTEST FAILED: common bytes match, lengths differ "
                f"({len(original)} vs {len(rebuilt)})"
            )
        else:
            print(
                f"SELFTEST FAILED: first difference at 0x{first_difference:x} "
                f"(original=0x{original[first_difference]:02x}, "
                f"rebuilt=0x{rebuilt[first_difference]:02x}), "
                f"lengths {len(original)} vs {len(rebuilt)}"
            )
        return 1


def parse_integer(value: str) -> int:
    try:
        return int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer value: {value}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    pack_parser = subparsers.add_parser("pack", help="pack a legacy boot image")
    pack_parser.add_argument("--kernel", type=Path, required=True)
    pack_parser.add_argument("--ramdisk", type=Path, required=True)
    pack_parser.add_argument("--dt", type=Path, required=True)
    pack_parser.add_argument("--second", type=Path)
    pack_parser.add_argument("--tail", type=Path)
    pack_parser.add_argument("--cmdline", required=True)
    pack_parser.add_argument("--kernel-addr", type=parse_integer, required=True)
    pack_parser.add_argument("--ramdisk-addr", type=parse_integer, required=True)
    pack_parser.add_argument("--second-addr", type=parse_integer, default=0xF00000)
    pack_parser.add_argument("--tags-addr", type=parse_integer, required=True)
    pack_parser.add_argument("--page-size", type=parse_integer, required=True)
    pack_parser.add_argument("--board-name", default="")
    pack_parser.add_argument("--unused", type=parse_integer, default=0)
    pack_parser.add_argument("--image-size", type=parse_integer)
    pack_parser.add_argument("--out", type=Path, required=True)

    unpack_parser = subparsers.add_parser("unpack", help="unpack a legacy boot image")
    unpack_parser.add_argument("image", type=Path)
    unpack_parser.add_argument("output_dir", type=Path)

    selftest_parser = subparsers.add_parser("selftest", help="round-trip the recovered stock boot image")
    selftest_parser.add_argument("--image", type=Path, default=sample_path())

    args = parser.parse_args(argv)
    try:
        if args.command == "pack":
            result = pack_image(
                kernel_path=args.kernel,
                ramdisk_path=args.ramdisk,
                dt_path=args.dt,
                second_path=args.second,
                tail_path=args.tail,
                output_path=args.out,
                cmdline=args.cmdline,
                kernel_addr=args.kernel_addr,
                ramdisk_addr=args.ramdisk_addr,
                second_addr=args.second_addr,
                tags_addr=args.tags_addr,
                page_size=args.page_size,
                board_name=args.board_name,
                unused=args.unused,
                image_size=args.image_size,
            )
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "unpack":
            result = unpack_image(args.image, args.output_dir)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        return selftest(args.image)
    except (OSError, ValueError, struct.error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
