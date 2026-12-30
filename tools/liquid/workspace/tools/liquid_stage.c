#define _FILE_OFFSET_BITS 64
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

#define MIB (1024LL * 1024)
#define CHUNK 64
#define START 2048
#define LENGTH (3072 + 4096 + 32)
#define STAGING "/data/local/tmp/liquid-transfer"

static unsigned char buffer[MIB];
static unsigned char other[MIB];

static void require(int success, const char *message)
{
    if (!success) {
        fprintf(stderr, "ERROR %s (%s)\n", message, strerror(errno));
        exit(1);
    }
}

static long long number(const char *path)
{
    FILE *stream = fopen(path, "r");
    long long value;
    require(stream && fscanf(stream, "%lld", &value) == 1, path);
    fclose(stream);
    return value;
}

static int open_target(int writing)
{
    uint64_t bytes;
    uint32_t super[256];
    int target = open("/dev/block/mmcblk0p13", writing ? O_RDWR : O_RDONLY);
    require(target >= 0, "open userdata");
    require(ioctl(target, BLKGETSIZE64, &bytes) == 0 && bytes == 53695437LL * 512,
            "unexpected userdata length");
    require(number("/sys/class/block/mmcblk0p13/start") == 7208960 &&
            number("/sys/class/block/mmcblk0p12/start") == 917504 &&
            number("/sys/class/block/mmcblk0p12/size") == 6291456 &&
            number("/sys/class/block/mmcblk0p14/start") == 60904397, "unexpected layout");
    require(pread(target, super, sizeof(super), 1024) == sizeof(super), "read superblock");
    require((super[14] & 65535) == 0xef53 && super[1] == 262144 &&
            super[6] == 2 && super[84] == 0 && !(super[24] & 0x80),
            "expected 1 GiB ext4 with 4 KiB blocks");
    return target;
}

static void scan(int target)
{
    for (int index = 0; index < LENGTH; index += CHUNK) {
        int occupied = 0;
        for (int offset = index; offset < index + CHUNK && offset < LENGTH; ++offset) {
            require(pread(target, buffer, MIB, (START + offset) * MIB) == MIB, "scan");
            if (memcmp(buffer, other, MIB)) {
                occupied = 1;
                break;
            }
        }
        printf("%d %s\n", index, occupied ? "used" : "zero");
        fflush(stdout);
    }
}

static void transfer(int target, int index, int writing)
{
    int length = LENGTH - index < CHUNK ? LENGTH - index : CHUNK;
    int file = open(STAGING, O_NOFOLLOW | (writing ? O_RDONLY : O_WRONLY | O_CREAT | O_EXCL), 0600);
    struct stat details;
    require(file >= 0 && !fstat(file, &details) && S_ISREG(details.st_mode) &&
            details.st_nlink == 1, "staging file");
    if (writing) {
        require(details.st_size == length * MIB, "wrong length");
        for (int offset = 0; offset < length; ++offset) {
            require(pread(file, buffer, MIB, offset * MIB) == MIB, "read input");
            require(pwrite(target, buffer, MIB, (START + index + offset) * MIB) == MIB, "stage");
        }
        require(fsync(target) == 0, "sync");
        posix_fadvise(target, (START + index) * MIB, length * MIB, POSIX_FADV_DONTNEED);
    }
    for (int offset = 0; offset < length; ++offset) {
        require(pread(target, buffer, MIB, (START + index + offset) * MIB) == MIB, "read back");
        if (writing) {
            require(pread(file, other, MIB, offset * MIB) == MIB && !memcmp(buffer, other, MIB),
                    "compare");
        } else {
            require(write(file, buffer, MIB) == MIB, "save");
        }
    }
    if (!writing)
        require(fchown(file, 2000, 2000) == 0, "staging owner");
    require(close(file) == 0, "close staging file");
}

int main(int argc, char **argv)
{
    require(argc >= 2, "expected scan, read or write");
    int writing = !strcmp(argv[1], "write");
    int target = open_target(writing);
    if (argc == 2 && !strcmp(argv[1], "scan")) {
        scan(target);
    } else {
        require(argc == 3 && (writing || !strcmp(argv[1], "read")), "expected chunk offset");
        char *end;
        long index = strtol(argv[2], &end, 10);
        require(end != argv[2] && !*end && index >= 0 && index < LENGTH && index % CHUNK == 0,
                "invalid offset");
        transfer(target, index, writing);
    }
    require(close(target) == 0, "close target");
    puts("LIQUID_OK");
    return 0;
}
