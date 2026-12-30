package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"hash/crc32"
	"os"
	"strconv"
	"strings"
)

const (
	mib     = 1024 * 1024
	sectors = 61071360
	start   = 7208960
	length  = 53695437
)

var little = binary.LittleEndian

func check(condition bool, detail string) {
	if !condition {
		fmt.Fprintln(os.Stderr, "ERROR", detail)
		os.Exit(1)
	}
}

func readAt(file *os.File, data []byte, offset int64) {
	count, err := file.ReadAt(data, offset)
	check(err == nil && count == len(data), "short read at "+strconv.FormatInt(offset, 10))
}

func number(path string) int64 {
	data, err := os.ReadFile(path)
	check(err == nil, path)
	value, err := strconv.ParseInt(strings.TrimSpace(string(data)), 10, 64)
	check(err == nil, path)
	return value
}

func table(disk *os.File, location, peer uint64) ([]byte, []byte) {
	header := make([]byte, 512)
	readAt(disk, header, int64(location)*512)
	check(string(header[:8]) == "EFI PART" && little.Uint32(header[12:]) == 92, "GPT header")
	check(little.Uint64(header[24:]) == location && little.Uint64(header[32:]) == peer, "GPT location")
	expected := little.Uint32(header[16:])
	little.PutUint32(header[16:], 0)
	check(crc32.ChecksumIEEE(header[:92]) == expected, "GPT header CRC")
	count := little.Uint32(header[80:])
	check(count >= 19 && count <= 512 && little.Uint32(header[84:]) == 128, "GPT array size")
	entries := make([]byte, count*128)
	array := little.Uint64(header[72:])
	check(array >= 2 && array+uint64(len(entries)+511)/512 < sectors, "GPT array location")
	readAt(disk, entries, int64(array)*512)
	check(crc32.ChecksumIEEE(entries) == little.Uint32(header[88:]), "GPT table CRC")
	fmt.Printf("GPT %d header=%08x array=%d entries=%d crc=%08x usable=%d..%d\n", location, expected, array, count, little.Uint32(header[88:]), little.Uint64(header[40:]), little.Uint64(header[48:]))
	return entries, header[40:72]
}

func auditLayout(disk *os.File) {
	check(number("/sys/class/block/mmcblk0/size") == sectors, "disk size")
	primary, primaryInfo := table(disk, 1, sectors-1)
	backup, backupInfo := table(disk, sectors-1, 1)
	check(bytes.Equal(primaryInfo, backupInfo), "GPT disk ID or bounds differ")
	width := max(len(primary), len(backup))
	left, right := make([]byte, width), make([]byte, width)
	copy(left, primary)
	copy(right, backup)
	for pos := 0; pos < width; pos += 128 {
		if !bytes.Equal(left[pos:pos+128], right[pos:pos+128]) {
			fmt.Printf("DIFF p%d primary=%d..%d backup=%d..%d\n", pos/128+1, little.Uint64(left[pos+32:]), little.Uint64(left[pos+40:]), little.Uint64(right[pos+32:]), little.Uint64(right[pos+40:]))
		}
	}
	if bytes.Equal(left, right) {
		fmt.Println("GPT_ENTRIES_MATCH")
	}
	last := little.Uint64(primaryInfo) - 1
	for index := 0; index < len(primary); index += 128 {
		entry := primary[index : index+128]
		if bytes.Equal(entry[:16], make([]byte, 16)) {
			check(index >= 19*128, "missing partition")
			continue
		}
		part := index/128 + 1
		first := little.Uint64(entry[32:])
		end := little.Uint64(entry[40:])
		check(part <= 19 && first > last && end >= first && end <= little.Uint64(primaryInfo[8:]), "overlap or range")
		last = end
		name := ""
		for pos := 56; pos < 128 && entry[pos] != 0; pos += 2 {
			name += string(entry[pos])
		}
		path := fmt.Sprintf("/sys/class/block/mmcblk0p%d/", part)
		check(number(path+"start") == int64(first) && number(path+"size") == int64(end-first+1), path)
		check(part != 13 || (name == "userdata" && first == start && end-first+1 == length), "userdata")
		fmt.Printf("PART %d %s %d %d", part, name, first, end-first+1)
		if end-first+1 >= 8 {
			head := make([]byte, 4096)
			readAt(disk, head, int64(first)*512)
			super := head[1024:]
			switch {
			case string(head[:8]) == "ANDROID!":
				fmt.Printf(" Android kernel=%d ramdisk=%d page=%d dt=%d", little.Uint32(head[8:]), little.Uint32(head[16:]), little.Uint32(head[36:]), little.Uint32(head[40:]))
			case little.Uint16(super[56:]) == 0xef53:
				blocks := little.Uint32(super[4:])
				shift := little.Uint32(super[24:])
				fmt.Printf(" ext blocks=%d blocksize=%d", blocks, 1024<<shift)
				if part == 13 {
					check(blocks == 262144 && shift == 2 && little.Uint32(super[336:]) == 0 && little.Uint32(super[96:])&128 == 0, "userdata filesystem size")
				}
			case string(head[:4]) == "\x7fELF":
				fmt.Print(" ELF")
			case bytes.Contains(head[:90], []byte("FAT")):
				fmt.Print(" FAT")
			}
			check(part != 13 || little.Uint16(super[56:]) == 0xef53, "userdata filesystem")
		}
		fmt.Println()
	}
	fmt.Println("LAYOUT_OK")
}

func main() {
	check(len(os.Args) == 2 && (os.Args[1] == "layout" || os.Args[1] == "trial"), "expected layout or trial")
	disk, err := os.Open("/dev/block/mmcblk0")
	check(err == nil, "open eMMC")
	defer disk.Close()
	auditLayout(disk)
	if os.Args[1] == "layout" {
		return
	}
	data := make([]byte, 64*mib)
	zero := make([]byte, mib)
	for offset := 0; offset < 7200; offset += 64 {
		if offset == 7168 {
			data = data[:32*mib]
		}
		readAt(disk, data, start*512+int64(2048+offset)*mib)
		empty := true
		for pos := 0; pos < len(data); pos += mib {
			if !bytes.Equal(data[pos:pos+mib], zero) {
				empty = false
				break
			}
		}
		if empty {
			fmt.Printf("BLOCK %d zero\n", offset)
		} else {
			fmt.Printf("BLOCK %d %x\n", offset, sha256.Sum256(data))
		}
	}
	fmt.Println("TRIAL_OK")
}
