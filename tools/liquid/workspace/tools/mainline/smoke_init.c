/* PID 1 only in QEMU's ARM virt initramfs. No Android init or policy load. */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <dirent.h>
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/android/binder.h>
#include <linux/fs.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

_Static_assert(sizeof(void *) == 4, "ARM32 probe required");
_Static_assert(BINDER_CURRENT_PROTOCOL_VERSION == 8, "Binder64 ABI required");

#define NOTE(...) printf("VIRT-SMOKE " __VA_ARGS__)
#define CHECK(expr) do { errno = 0; if (!(expr)) fail(#expr); } while (0)

static _Noreturn void stop(void)
{
    reboot(RB_POWER_OFF); /* PSCI on virt. Returning is a failure, not a pass. */
    NOTE("FAIL poweroff errno=%d\n", errno);
    _exit(1);
}

static _Noreturn void fail(const char *what)
{
    NOTE("FAIL %s errno=%d\n", what, errno);
    stop();
}

static int open_read(const char *path)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) fail(path);
    return fd;
}

static void expect_bytes(const char *path, const char *expected, size_t size)
{
    char buf[128];
    int fd = open_read(path);
    CHECK(size < sizeof(buf));
    if (read(fd, buf, sizeof(buf)) != (ssize_t)size || memcmp(buf, expected, size))
        fail(path);
    close(fd);
}

static void check_binder(void)
{
    const char *names[] = {"binder", "hwbinder", "vndbinder"};
    struct stat st;
    CHECK(mkdir("/dev/binderfs", 0755) == 0);
    CHECK(mount("binder", "/dev/binderfs", "binder", 0, "stats=global") == 0);
    CHECK(stat("/dev/binderfs/binder_logs", &st) == 0 && S_ISDIR(st.st_mode));
    NOTE("binderfs=mounted stats=global\n");
    for (size_t i = 0; i < sizeof(names) / sizeof(*names); i++) {
        char path[64];
        struct binder_version v = {0};
        snprintf(path, sizeof(path), "/dev/binderfs/%s", names[i]);
        int fd = open(path, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0) fail(path);
        CHECK(fstat(fd, &st) == 0 && S_ISCHR(st.st_mode));
        CHECK(ioctl(fd, BINDER_VERSION, &v) == 0);
        close(fd);
        NOTE("%s=%d\n", names[i], v.protocol_version);
        CHECK(v.protocol_version == 8);
    }
}

static int numbered(const char *name, const char *prefix)
{
    size_t n = strlen(prefix);
    return !strncmp(name, prefix, n) && name[n] &&
           strspn(name + n, "0123456789") == strlen(name + n);
}

static void check_storage(int with_system)
{
    struct stat st;
    CHECK(lstat("/sys/bus/mmc", &st) == -1 && errno == ENOENT);
    CHECK(lstat("/sys/class/mmc_host", &st) == -1 && errno == ENOENT);
    DIR *dir = opendir("/sys/class/block");
    CHECK(dir != NULL);
    int vda = 0;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) {
            if (errno) fail("readdir /sys/class/block");
            break;
        }
        const char *name = entry->d_name;
        if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
        if (numbered(name, "ram") || numbered(name, "zram") || numbered(name, "loop")) continue;
        if (with_system && !strcmp(name, "vda")) vda++;
        else fail(name);
    }
    closedir(dir);
    CHECK(vda == with_system);
    NOTE("mmc=absent vda=%d\n", vda);
}

static void check_android(void)
{
    int fd = open_read("/dev/vda");
    int ro = 0;
    CHECK(ioctl(fd, BLKROGET, &ro) == 0 && ro == 1);
    close(fd);
    CHECK(mkdir("/image", 0700) == 0);
    CHECK(mount("/dev/vda", "/image", "ext4",
                MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC | MS_NOSYMFOLLOW,
                "noload") == 0);
    NOTE("vda=readonly ext4=ro,noload,nodev,nosuid,noexec,nosymfollow\n");

    FILE *fp = fdopen(open_read("/image/system/build.prop"), "r");
    CHECK(fp != NULL);
    unsigned int found = 0;
    char *line = NULL;
    size_t cap = 0;
    while (getline(&line, &cap, fp) >= 0) {
        line[strcspn(line, "\r\n")] = '\0';
        if (!strncmp(line, "ro.build.version.release=", 25)) {
            CHECK(!strcmp(line, "ro.build.version.release=12"));
            found |= 1;
        } else if (!strncmp(line, "ro.build.version.sdk=", 21)) {
            CHECK(!strcmp(line, "ro.build.version.sdk=31"));
            found |= 2;
        } else if (!strncmp(line, "ro.product.cpu.abi=", 19)) {
            CHECK(!strcmp(line, "ro.product.cpu.abi=armeabi-v7a"));
            found |= 4;
        }
    }
    CHECK(feof(fp) && !ferror(fp) && found == 7);
    free(line);
    fclose(fp);
    NOTE("android=12 sdk=31 abi=armeabi-v7a\n");

    Elf32_Ehdr eh;
    fd = open_read("/image/system/bin/toybox");
    CHECK(read(fd, &eh, sizeof(eh)) == sizeof(eh));
    close(fd);
    CHECK(!memcmp(eh.e_ident, ELFMAG, SELFMAG) && eh.e_ident[EI_CLASS] == ELFCLASS32 &&
          eh.e_ident[EI_DATA] == ELFDATA2LSB && eh.e_machine == EM_ARM &&
          eh.e_type == ET_DYN && eh.e_ehsize == sizeof(eh));
    NOTE("toybox=ELF32-ARM-LE-ET_DYN\n");
    CHECK(umount("/image") == 0);
}

/* Only the hash-pinned initramfs subset is executable, never the image. */
static void run_toybox(void)
{
    int ends[2], status;
    CHECK(mkdir("/proc", 0755) == 0);
    CHECK(mount("proc", "/proc", "proc", MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL) == 0);
    CHECK(pipe2(ends, O_CLOEXEC) == 0);
    pid_t child = fork();
    CHECK(child >= 0);
    if (!child) {
        int sink = open("/dev/null", O_RDWR | O_CLOEXEC | O_NOFOLLOW);
        if (sink < 0 || dup2(sink, STDIN_FILENO) < 0 || dup2(sink, STDERR_FILENO) < 0 ||
            dup2(ends[1], STDOUT_FILENO) < 0) _exit(124);
        if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || setgroups(0, NULL) ||
            setresgid(65534, 65534, 65534) || setresuid(65534, 65534, 65534) ||
            getuid() != 65534 || geteuid() != 65534 || getgid() != 65534 ||
            getegid() != 65534 || getgroups(0, NULL) != 0) _exit(125);
        char *const argv[] = {"/system/bin/toybox", "id", "-u", NULL};
        char *const env[] = {"ANDROID_ROOT=/system", "LD_LIBRARY_PATH=/system/lib", NULL};
        execve(argv[0], argv, env);
        _exit(errno == ENOENT ? 127 : 126);
    }
    close(ends[1]);
    char output[sizeof("65534\n")]; /* One extra byte to reject any additional output. */
    size_t used = 0;
    while (used < sizeof(output)) {
        ssize_t n = read(ends[0], output + used, sizeof(output) - used);
        CHECK(n >= 0);
        if (!n) break;
        used += n;
    }
    close(ends[0]);
    CHECK(waitpid(child, &status, 0) == child);
    NOTE("toybox_wait_status=%d stdout_bytes=%zu\n", status, used);
    CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0);
    CHECK(used == 6 && !memcmp(output, "65534\n", 6));
    NOTE("toybox_id_u=65534 no_new_privs=1\n");
}

int main(int argc, char **argv)
{
    if (getpid() != 1) return 2;
    setbuf(stdout, NULL);
    int with_system = argc >= 2 && !strcmp(argv[1], "--with-system");
    int toybox = argc == 3 && !strcmp(argv[2], "--run-toybox");
    CHECK(argc == 1 || (with_system && (argc == 2 || toybox)));
    CHECK(mkdir("/sys", 0755) == 0);
    CHECK(mount("sysfs", "/sys", "sysfs", MS_NODEV | MS_NOEXEC | MS_NOSUID, NULL) == 0);
    expect_bytes("/sys/firmware/devicetree/base/compatible", "linux,dummy-virt", sizeof("linux,dummy-virt"));
    NOTE("machine=linux,dummy-virt probe=ARM32\n");
    CHECK(mount("devtmpfs", "/dev", "devtmpfs", MS_NOSUID | MS_NOEXEC, NULL) == 0);
    CHECK(mount("selinuxfs", "/sys/fs/selinux", "selinuxfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL) == 0);
    expect_bytes("/sys/fs/selinux/enforce", "1", 1);
    NOTE("kernel_enforcing=1 android_policy=not_loaded\n");
    check_binder();
    check_storage(with_system);
    if (with_system) check_android();
    if (toybox) run_toybox();
    expect_bytes("/sys/fs/selinux/enforce", "1", 1);
    NOTE("PASS\n");
    stop();
}
