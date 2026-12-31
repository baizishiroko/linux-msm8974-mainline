/* Minimal static raw block / mem tool for LIQUID 4.3 (push_chunk read/write/verify). */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <dirent.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <sys/mount.h>
#include <sys/stat.h>

static void dump_file(const char *p)
{
    int fd = open(p, O_RDONLY | O_NONBLOCK);
    if (fd < 0) { printf("%s: ERR %s\n", p, strerror(errno)); return; }
    static char buf[262144];
    ssize_t r = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (r < 0) { printf("%s: READ ERR %s\n", p, strerror(errno)); return; }
    buf[r] = 0;
    printf("--- %s (%zd bytes) ---\n%s\n", p, r, buf);
}

static int write_result(const char *msg)
{
    int fd = open("/dev/lq_patch_result.txt", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) {
        fchmod(fd, 0644);
        write(fd, msg, strlen(msg));
        fsync(fd);
        close(fd);
    }
    sync();
    return 0;
}

static int replace_existing(const char *dst, const char *src)
{
    char buf[65536];
    struct stat st;
    int sfd, tfd;
    ssize_t n;
    size_t total = 0;

    sfd = open(src, O_RDONLY | O_NOFOLLOW);
    tfd = open(dst, O_WRONLY | O_NOFOLLOW);
    if (sfd < 0 || tfd < 0) {
        if (sfd >= 0) close(sfd);
        if (tfd >= 0) close(tfd);
        return -1;
    }
    if (fstat(tfd, &st) || !S_ISREG(st.st_mode) || ftruncate(tfd, 0)) {
        close(sfd);
        close(tfd);
        return -2;
    }
    while ((n = read(sfd, buf, sizeof(buf))) > 0) {
        ssize_t off = 0;
        while (off < n) {
            ssize_t w = write(tfd, buf + off, n - off);
            if (w <= 0) { close(sfd); close(tfd); return -3; }
            off += w;
        }
        total += (size_t)n;
    }
    close(sfd);
    if (n < 0 || fsync(tfd)) { close(tfd); return -4; }
    close(tfd);
    printf("patched %s (%zu bytes)\n", dst, total);
    return 0;
}

/* Only the known ARM32 trial module can be exchanged in either direction. */
#define GRALLOC_SIZE 13064
#define GRALLOC_PREV "/lq_gralloc_prev"

static int read_gralloc(const char *name, unsigned char *data)
{
    struct stat st;
    int fd = open(name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return -1;
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_size == GRALLOC_SIZE &&
             read(fd, data, GRALLOC_SIZE) == GRALLOC_SIZE;
    close(fd);
    return ok ? 0 : -1;
}

static int same_gralloc(const char *a, const char *b)
{
    unsigned char left[GRALLOC_SIZE], right[GRALLOC_SIZE];

    return !read_gralloc(a, left) && !read_gralloc(b, right) &&
           !memcmp(left, right, sizeof(left));
}

/* Only install LIQUID trial sidecars. Never replace stock EGL or gralloc. */
static int install_mesa(const char *rel, const char *src, const char *dst)
{
    static const char *const files[] = {
        "vendor/lib/libglapi.so",
        "vendor/lib/libgallium_dri.so",
        "vendor/lib/liblqdma.so",
        "vendor/lib/hw/gralloc.lq.so",
        "vendor/lib/egl/libEGL_lq.so",
        "vendor/lib/egl/libGLESv1_CM_lq.so",
        "vendor/lib/egl/libGLESv2_lq.so",
        "vendor/etc/init/liquid-mesa.rc",
    };
    char stage[32], tmp[800];
    struct stat st;
    size_t i;
    int fd, rc;
    int update = !access(GRALLOC_PREV, F_OK);

    for (i = 0; i < sizeof(files) / sizeof(files[0]); i++)
        if (!strcmp(rel, files[i]))
            break;
    if (i == sizeof(files) / sizeof(files[0]))
        return -1;
    snprintf(stage, sizeof(stage), "/lqstg_%zu", i);
    if (strcmp(src, stage) || lstat(src, &st) || !S_ISREG(st.st_mode) ||
        st.st_size <= 0 || st.st_size > 16 * 1024 * 1024)
        return -2;
    if (update) {
        if (strcmp(rel, "vendor/lib/hw/gralloc.lq.so"))
            return -4;
        if (same_gralloc(dst, src))
            return 0;
        if (!same_gralloc(dst, GRALLOC_PREV))
            return -5;
    }
    snprintf(tmp, sizeof(tmp), "%s.tmp.XXXXXX", dst);
    fd = mkstemp(tmp);
    if (fd < 0)
        return -3;
    rc = fchmod(fd, 0644);
    close(fd);
    if (!rc)
        rc = replace_existing(tmp, src);
    if (!rc && update) {
        int dir = open("/dev/lqsystem/vendor/lib/hw", O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
        if (dir < 0 || !same_gralloc(tmp, src) || !same_gralloc(dst, GRALLOC_PREV) ||
            rename(tmp, dst) || fsync(dir) || !same_gralloc(dst, src))
            rc = -6;
        if (dir >= 0)
            close(dir);
    } else if (!rc) {
        /* Initial installation must refuse existing destinations. */
        rc = link(tmp, dst);
    }
    unlink(tmp);
    return rc;
}

static void apply_p12_patch(const char *list)
{
    char line[1024], report[8192];
    size_t roff = 0;
    char platform[32] = {0};
    int id = open("/sys/devices/system/soc/soc0/hw_platform", O_RDONLY);
    if (id < 0) return;
    ssize_t n = read(id, platform, sizeof(platform) - 1);
    close(id);
    platform[strcspn(platform, "\r\n")] = 0;
    if (n <= 0 || strcmp(platform, "Liquid")) {
        write_result("P12_PATCH_FAIL platform\n");
        return;
    }
    int mesa = !strcmp(list, "/lq_patch.list") && !access("/lq_mesa", F_OK);
    int fd = open(list, O_RDONLY | O_NOFOLLOW);
    if (fd < 0)
        return;
    if (mkdir("/dev/lqsystem", 0755) && errno != EEXIST) {
        close(fd);
        write_result("P12_PATCH_FAIL mkdir\n");
        return;
    }
    if (mount("/dev/block/mmcblk0p12", "/dev/lqsystem", "ext4", MS_NOSUID, NULL)) {
        close(fd);
        write_result("P12_PATCH_FAIL mount\n");
        return;
    }
    int ok = 0, fail = 0;
    ssize_t r;
    size_t pos = 0;
    char raw[32768];
    while ((r = read(fd, raw + pos, sizeof(raw) - 1 - pos)) > 0) {
        pos += (size_t)r;
        raw[pos] = 0;
        char *p = raw;
        while (1) {
            char *nl = strchr(p, '\n');
            if (!nl) break;
            size_t ll = (size_t)(nl - p);
            if (ll >= sizeof(line)) ll = sizeof(line) - 1;
            memcpy(line, p, ll);
            line[ll] = 0;
            p = nl + 1;
            char rel[512], stg[512];
            if (sscanf(line, "%511s %511s", rel, stg) != 2) continue;
            if (rel[0] == '/' || strstr(rel, "..")) continue;
            if (!mesa && strncmp(rel, "vendor/etc/", 11) != 0 &&
                strncmp(rel, "system/etc/init/", 16) != 0 &&
                strcmp(rel, "system/etc/vintf/compatibility_matrix.6.xml") != 0 &&
                strcmp(rel, "vendor/build.prop") != 0 &&
                strcmp(rel, "vendor/bin/liquid-usb-setup.sh") != 0)
                continue;
            char dst[768];
            snprintf(dst, sizeof(dst), "/dev/lqsystem/%s", rel);
            /* Init action is last: never activate a partial installation. */
            int rc = mesa ? (fail ? -1 : install_mesa(rel, stg, dst)) :
                     replace_existing(dst, stg);
            if (rc == 0) ok++; else fail++;
            roff += (size_t)snprintf(report + roff, sizeof(report) - roff, "%s rc=%d\n", rel, rc);
        }
        size_t rem = pos - (size_t)(p - raw);
        memmove(raw, p, rem);
        pos = rem;
    }
    close(fd);
    sync();
    int urc = umount("/dev/lqsystem");
    sync();
    roff += (size_t)snprintf(report + roff, sizeof(report) - roff,
                            "P12_PATCH_SUMMARY ok=%d fail=%d umount=%d\n", ok, fail, urc);
    write_result(report);
}

static int apply_p12_patch_if_requested(void)
{
    struct stat st;
    static time_t last_mtime = 0;
    static off_t last_size = -1;
    if (stat("/dev/lq_patch.list", &st)) {
        last_mtime = 0;
        last_size = -1;
        return 0;
    }
    if (st.st_mtime == last_mtime && st.st_size == last_size)
        return 0;
    last_mtime = st.st_mtime;
    last_size = st.st_size;
    apply_p12_patch("/dev/lq_patch.list");
    return 1;
}

static int is_zero_buf(const unsigned char *b, size_t n)
{
    size_t i;
    const uint64_t *q = (const uint64_t *)b;
    if ((n & 7) == 0) {
        size_t m = n / 8;
        for (i = 0; i < m; i++) {
            if (q[i]) return 0;
        }
        return 1;
    }
    for (i = 0; i < n; i++) if (b[i]) return 0;
    return 1;
}

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "dump-logs")) {
        static const struct { const char *path; unsigned long phys; size_t len; } chunks[] = {
            { "/dev/lq_lqr.bin",    0x7e100000UL, 0x100000 },
            { "/dev/lq_usb_tr.bin", 0x7e280000UL, 0x1000 },
            { "/dev/lq_lqr2.bin",   0x7e400000UL, 0x400000 },
            { "/dev/lq_lqlog.bin",  0x7e800000UL, 0x200000 },
        };
        char hwbuf[128] = {0};
        ssize_t hwn = -1;
        int hfd = open("/sys/devices/system/soc/soc0/hw_platform", O_RDONLY);
        if (hfd >= 0) { hwn = read(hfd, hwbuf, sizeof(hwbuf)); close(hfd); }
        int mfd = open("/dev/mem", O_RDONLY | O_SYNC);
        if (mfd < 0) { perror("open /dev/mem"); return 1; }
        int rc = 0;
        for (size_t i = 0; i < sizeof(chunks) / sizeof(chunks[0]); i++) {
            unsigned char *m = mmap(NULL, chunks[i].len, PROT_READ, MAP_SHARED, mfd, (off_t)chunks[i].phys);
            if (m == MAP_FAILED) { perror("mmap dump"); rc = 1; continue; }
            int f = open(chunks[i].path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
            if (f < 0) { perror("open out dump"); munmap(m, chunks[i].len); rc = 1; continue; }
            fchmod(f, 0644);
            size_t off = 0;
            while (off < chunks[i].len) {
                ssize_t w = write(f, m + off, chunks[i].len - off);
                if (w <= 0) { perror("write dump"); rc = 1; break; }
                off += (size_t)w;
            }
            fsync(f);
            close(f);
            munmap(m, chunks[i].len);
        }
        close(mfd);
        sync();
        apply_p12_patch(access("/lq_patch.list", F_OK) == 0 ?
                        "/lq_patch.list" : "/dev/lq_patch.list");
        int ofd = open("/dev/lq_id.txt", O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (ofd >= 0) {
            fchmod(ofd, 0644);
            if (hwn > 0) (void)write(ofd, hwbuf, (size_t)hwn);
            fsync(ofd);
            close(ofd);
        }
        sync();
        puts("DUMP_LOGS_DONE");
        return rc;
    }
    if (argc == 2 && !strcmp(argv[1], "watch-patch")) {
        for (;;) {
            if (apply_p12_patch_if_requested())
                printf("WATCH_PATCH_APPLIED\n");
            sleep(1);
        }
        return 0;
    }
    if (argc >= 3 && !strcmp(argv[1], "phycr-read")) {
        int fd = open("/dev/mem", O_RDWR | O_SYNC);
        if (fd < 0) { perror("open PHY CR"); return 1; }
        unsigned char *base = mmap(NULL, 4096, PROT_READ | PROT_WRITE,
                                   MAP_SHARED, fd, (off_t)0xf92f8000);
        if (base == MAP_FAILED) { perror("map PHY CR"); close(fd); return 1; }
        volatile uint32_t *qs = (volatile uint32_t *)(base + 0x800);
        int rc = 0;
        for (int i = 2; i < argc; i++) {
            unsigned addr = strtoul(argv[i], NULL, 0), value = 0;
            qs[0x3c / 4] = addr;
            qs[0x44 / 4] = 1;
            for (int pass = 0; pass < 3; pass++) {
                unsigned offset = pass ? 0x4c : 0x44;
                int spins = 100000;
                if (pass) qs[offset / 4] = 1;
                while (qs[offset / 4] && --spins) { }
                if (!spins) { rc = 1; break; }
                if (pass) value = qs[0x40 / 4];
            }
            if (rc) { fprintf(stderr, "PHY_CR_TIMEOUT address=0x%x\n", addr); break; }
            printf("PHYCR[0x%x]=0x%x\n", addr, value);
        }
        munmap(base, 4096);
        close(fd);
        return rc;
    }
    if (argc == 2 && (!strcmp(argv[1], "mount-p12-ro") ||
                      !strcmp(argv[1], "mount-p12-rw"))) {
        int readonly = !strcmp(argv[1], "mount-p12-ro");
        unsigned long flags = MS_NOSUID | MS_NODEV | MS_NOEXEC;
        if (mkdir("/dev/lqsystem", 0755) && errno != EEXIST) {
            perror("mkdir p12 mountpoint");
            return 1;
        }
        if (readonly) flags |= MS_RDONLY;
        if (mount("/dev/block/mmcblk0p12", "/dev/lqsystem", "ext4",
                  flags, readonly ? "noload" : "")) {
            perror("mount p12");
            return 1;
        }
        puts(readonly ? "P12_MOUNTED_RO" : "P12_MOUNTED_RW");
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "umount-system")) {
        int n = 0;
        while (umount2("/system", MNT_DETACH) == 0) n++;
        sync();
        printf("UMOUNTED_SYSTEM_ROUNDS=%d\n", n);
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "umount-p12")) {
        sync();
        if (umount("/dev/lqsystem")) { perror("umount p12"); return 1; }
        puts("P12_UNMOUNTED");
        return 0;
    }
    if (argc == 4 && !strcmp(argv[1], "replace-file")) {
        char buf[16384];
        struct stat st;
        int source, target, rc = 1;
        ssize_t n;
        if (strncmp(argv[3], "/dev/lqsystem/vendor/etc/", 25) ||
            strstr(argv[3], "/../")) {
            fputs("replacement target outside mounted vendor/etc\n", stderr);
            return 2;
        }
        source = open(argv[2], O_RDONLY | O_NOFOLLOW);
        target = open(argv[3], O_WRONLY | O_NOFOLLOW);
        if (source < 0 || target < 0) { perror("open replacement"); goto copy_out; }
        if (fstat(target, &st) || !S_ISREG(st.st_mode)) {
            fputs("replacement target must be an existing regular file\n", stderr);
            goto copy_out;
        }
        if (ftruncate(target, 0)) { perror("truncate replacement"); goto copy_out; }
        while ((n = read(source, buf, sizeof(buf))) > 0) {
            ssize_t done = 0;
            while (done < n) {
                ssize_t wrote = write(target, buf + done, n - done);
                if (wrote < 0 && errno == EINTR) continue;
                if (wrote <= 0) { perror("write replacement"); goto copy_out; }
                done += wrote;
            }
        }
        if (n < 0 || fsync(target)) { perror("sync replacement"); goto copy_out; }
        rc = 0;
        puts("FILE_REPLACED_PRESERVING_METADATA");
copy_out:
        if (source >= 0) close(source);
        if (target >= 0) close(target);
        return rc;
    }
    if (argc >= 2 && !strcmp(argv[1], "cat")) {
        for (int i = 2; i < argc; i++) dump_file(argv[i]);
        return 0;
    }
    if (argc >= 2 && !strcmp(argv[1], "ls")) {
        for (int i = 2; i < argc; i++) {
            DIR *d = opendir(argv[i]);
            if (!d) { printf("%s: %s\n", argv[i], strerror(errno)); continue; }
            struct dirent *e;
            printf("DIR %s:\n", argv[i]);
            while ((e = readdir(d)) != NULL) {
                if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
                char p[1024];
                snprintf(p, sizeof(p), "%s/%s", argv[i], e->d_name);
                struct stat st;
                if (stat(p, &st) == 0 && S_ISREG(st.st_mode) && st.st_size < 65536 && st.st_size > 0) {
                    dump_file(p);
                } else {
                    printf("  %s\n", e->d_name);
                }
            }
            closedir(d);
        }
        return 0;
    }
    if (argc >= 2 && !strcmp(argv[1], "sysrq")) {
        int fd = open("/proc/sysrq-trigger", O_WRONLY);
        if (fd >= 0) { write(fd, argv[2], 1); close(fd); }
        return 0;
    }
    if (argc >= 4 && !strcmp(argv[1], "regs")) {
        unsigned long long phys = strtoull(argv[2], NULL, 0);
        int n = atoi(argv[3]);
        int fd = open("/dev/mem", O_RDONLY | O_SYNC);
        if (fd < 0) { perror("open /dev/mem"); return 1; }
        unsigned long long base = phys & ~0xfffULL;
        size_t delta = (size_t)(phys - base);
        unsigned char *m = mmap(NULL, delta + n * 4 + 4096, PROT_READ, MAP_SHARED, fd, (off_t)base);
        if (m == MAP_FAILED) { perror("mmap"); close(fd); return 1; }
        for (int i = 0; i < n; i++) {
            volatile uint32_t *p = (volatile uint32_t *)(m + delta + i * 4);
            printf("0x%08llx: 0x%08x\n", phys + i * 4, *p);
        }
        munmap(m, delta + n * 4 + 4096);
        close(fd);
        return 0;
    }
    if (argc >= 4 && !strcmp(argv[1], "chmod")) {
        return chmod(argv[3], (mode_t)strtoul(argv[2], NULL, 0)) == 0 ? 0 : 1;
    }
    if (argc >= 6 && !strcmp(argv[1], "stdin_stream")) {
        const char *dev = argv[2];
        unsigned long long start_off = strtoull(argv[3], NULL, 0);
        size_t total = (size_t)strtoull(argv[4], NULL, 0);
        unsigned long long always_until = strtoull(argv[5], NULL, 0);
        int bfd = open(dev, O_WRONLY);
        if (bfd < 0) { perror("open blk"); return 1; }
        size_t sub = 4 * 1024 * 1024;
        unsigned char *buf = malloc(sub);
        size_t done = 0, written = 0, skipped = 0;
        while (done < total) {
            size_t want = total - done > sub ? sub : total - done;
            size_t got = 0;
            while (got < want) {
                ssize_t r = read(STDIN_FILENO, buf + got, want - got);
                if (r == 0) break;
                if (r < 0) { if (errno == EINTR) continue; perror("stdin read"); close(bfd); return 1; }
                got += (size_t)r;
            }
            if (got == 0) break;
            if (start_off + done >= always_until && is_zero_buf(buf, got)) {
                skipped += got;
            } else {
                size_t put = 0;
                while (put < got) {
                    ssize_t w = pwrite(bfd, buf + put, got - put, (off_t)(start_off + done + put));
                    if (w <= 0) { perror("pwrite"); close(bfd); return 1; }
                    put += (size_t)w;
                }
                written += got;
            }
            done += got;
            if (got < want) break;
        }
        fsync(bfd);
        close(bfd);
        free(buf);
        dprintf(STDERR_FILENO, "stdin_stream done=%zu written=%zu skipped=%zu\n", done, written, skipped);
        return done == total ? 0 : 1;
    }
    if (argc < 4) {
        fprintf(stderr, "usage:\n"
                " lqblk pread <blk_dev> <out_file> <offset_hex> [len_hex]\n"
                " lqblk pwrite <blk_dev> <in_file> <offset_hex>\n"
                " lqblk write_skip_zero <blk_dev> <in_file> <offset_hex>\n"
                " lqblk memread <phys_hex> <out_file> <len_hex>\n");
        return 2;
    }
    if (!strcmp(argv[1], "memread")) {
        unsigned long long phys = strtoull(argv[2], NULL, 0);
        size_t len = (size_t)strtoull(argv[4], NULL, 0);
        int fd = open("/dev/mem", O_RDONLY | O_SYNC);
        if (fd < 0) { perror("open /dev/mem"); return 1; }
        size_t ps = 4096;
        unsigned long long base = phys & ~((unsigned long long)ps - 1);
        size_t delta = (size_t)(phys - base);
        unsigned char *m = mmap(NULL, len + delta + ps, PROT_READ, MAP_SHARED, fd, (off_t)base);
        if (m == MAP_FAILED) { perror("mmap"); close(fd); return 1; }
        int ofd = open(argv[3], O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (ofd < 0) { perror("open out"); return 1; }
        size_t w = write(ofd, m + delta, len);
        close(ofd);
        munmap(m, len + delta + ps);
        close(fd);
        printf("memread ok %zu bytes\n", w);
        return w == len ? 0 : 1;
    }

    const char *dev = argv[2];
    const char *fn = argv[3];
    unsigned long long off = argc > 4 ? strtoull(argv[4], NULL, 0) : 0;

    if (!strcmp(argv[1], "pread")) {
        int bfd = open(dev, O_RDONLY);
        if (bfd < 0) { perror("open blk"); return 1; }
        int ofd = open(fn, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (ofd < 0) { perror("open out"); return 1; }
        size_t cap = argc > 5 ? (size_t)strtoull(argv[5], NULL, 0) : (size_t)off;
        if (argc <= 5) { /* pread <blk> <out> <offset> <len> */ }
        size_t len = argc > 5 ? cap : (size_t)off;
        if (argc <= 5) {
            /* allow 3-arg mode: pread <blk> <out> <offset_hex> <len_hex> */
            off = strtoull(argv[4], NULL, 0);
            len = 4 * 1024 * 1024;
        }
        if (lseek(bfd, (off_t)off, SEEK_SET) < 0) { perror("lseek"); return 1; }
        unsigned char *buf = malloc(1024 * 1024);
        size_t total = 0;
        while (total < len) {
            size_t chunk = len - total > 1024 * 1024 ? 1024 * 1024 : len - total;
            ssize_t r = read(bfd, buf, chunk);
            if (r <= 0) { perror("read"); close(bfd); close(ofd); return 1; }
            if (write(ofd, buf, r) != r) { perror("write"); return 1; }
            total += (size_t)r;
        }
        close(bfd);
        close(ofd);
        free(buf);
        printf("pread ok %zu bytes at 0x%llx\n", total, off);
        return 0;
    }

    int write_mode = !strcmp(argv[1], "pwrite") || !strcmp(argv[1], "write_skip_zero") || !strcmp(argv[1], "pwrite_rm");
    int skip_zero = !strcmp(argv[1], "write_skip_zero");
    if (!write_mode) { fprintf(stderr, "unknown mode %s\n", argv[1]); return 2; }

    int ifd = open(fn, O_RDONLY);
    if (ifd < 0) { perror("open infile"); return 1; }
    int bfd = open(dev, O_WRONLY);
    if (bfd < 0) { perror("open blk"); close(ifd); return 1; }

    struct stat st;
    if (fstat(ifd, &st) != 0) { perror("fstat"); return 1; }
    size_t flen = (size_t)st.st_size;

    size_t chunk = 4 * 1024 * 1024; /* 4 MiB */
    unsigned char *buf = malloc(chunk);
    size_t pos = 0, written = 0, skipped = 0;
    while (pos < flen) {
        size_t want = flen - pos > chunk ? chunk : flen - pos;
        size_t got = 0;
        while (got < want) {
            ssize_t r = read(ifd, buf + got, want - got);
            if (r <= 0) { perror("read chunk"); return 1; }
            got += (size_t)r;
        }
        if (skip_zero && is_zero_buf(buf, got)) {
            skipped += got;
        } else {
            size_t put = 0;
            while (put < got) {
                ssize_t w = pwrite(bfd, buf + put, got - put, (off_t)(off + pos + put));
                if (w <= 0) { perror("pwrite"); fprintf(stderr, "at 0x%llx\n", (unsigned long long)(off + pos + put)); return 1; }
                put += (size_t)w;
            }
            written += got;
        }
        pos += got;
    }
    fsync(bfd);
    close(bfd);
    close(ifd);
    free(buf);
    if (!strcmp(argv[1], "pwrite_rm")) unlink(fn);
    printf("pwrite ok written=%zu skipped_zero=%zu at off=0x%llx\n", written, skipped, off);
    return 0;
}
