/* Standalone init for the LIQUID in-memory Android 11 compatibility test. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/reboot.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <grp.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifndef GRND_NONBLOCK
#define GRND_NONBLOCK 0x0001
#endif

#ifndef RUN_TAG
#error "set unique RUN_TAG"
#endif

static int console = -1;
static void note(const char *format, ...) {
    char line[240];
    va_list ap;
    va_start(ap, format);
    vsnprintf(line, sizeof(line), format, ap);
    va_end(ap);
    dprintf(console, "<3>RAM11-" RUN_TAG " %s\n", line);
}

static void recover(void) {
    note("return=bootloader");
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART2, "bootloader");
    for (;;) pause();  /* Independent kernel deadline remains armed. */
}

static int get_text(const char *path, char *out, size_t len) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = read(fd, out, len - 1);
    close(fd);
    if (n <= 0) return -1;
    out[n] = '\0';
    return 0;
}

static int make_device(const char *source, const char *name) {
    char dev[48];
    unsigned a, b;
    if (get_text(source, dev, sizeof(dev)) || sscanf(dev, "%u:%u", &a, &b) != 2)
        return -1;
    return mknod(name, S_IFCHR | 0600, makedev(a, b));
}

static int binder(const char *name) {
    char src[120], path[64];
    snprintf(src, sizeof(src), "/sys/class/misc/%s/dev", name);
    snprintf(path, sizeof(path), "/dev/%s", name);
    if (make_device(src, path)) return -1;
    int fd = open(path, O_RDWR | O_CLOEXEC), version = -1;
    if (fd < 0) return -1;
    if (ioctl(fd, _IOWR('b', 9, int), &version) < 0) version = -1;
    close(fd);
    return version;
}

/* Only a one-byte kernel response is readiness. Do not read the fallback device. */
static long long monotonic_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) return -1;
    return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int entropy_ready(void) {
    long long start = monotonic_ms();
    if (start < 0) { note("entropy=error"); return 0; }
    long long limit = start < 40000 ? start + 5000 : 45000;
    for (int attempt = 0; attempt < 101; ++attempt) {
        unsigned char byte;
        long long now = monotonic_ms();
        if (now < 0) { note("entropy=error"); return 0; }
        if (now >= limit) break;
        long result = syscall(SYS_getrandom, &byte, sizeof(byte), GRND_NONBLOCK);
        if (result == 1) {
            note("entropy=%s", attempt ? "delayed" : "ready");
            return 1;
        }
        if (result != -1 || errno != EAGAIN) {
            note("entropy=%s", result == -1 && errno == ENOSYS ? "unsupported" : "error");
            return 0;
        }
        now = monotonic_ms();
        if (now < 0) { note("entropy=error"); return 0; }
        if (now >= limit || attempt == 100) break;
        usleep((useconds_t)(limit - now < 50 ? limit - now : 50) * 1000);
    }
    note("entropy=timeout");
    return 0;
}

static const char *access_result(int rc) {
    if (rc == 0) return "ok";
    switch (errno) {
    case EACCES: return "denied";
    case EPERM: return "forbidden";
    case ENOENT: return "missing";
    default: return "error";
    }
}

/* Called after dropping credentials. No device data or context text is logged.
 * The inherited note descriptor closes on exec; do not give Android a log fd. */
static void manager_checks(void) {
    int fd = open("/dev/urandom", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    const char *rng = access_result(fd < 0 ? -1 : 0);
    if (fd >= 0) close(fd);
    note("system_urandom=%s", rng);
    note("system_binder_access=%s", access_result(access("/dev/binder", R_OK | W_OK)));
    note("system_status_access=%s", access_result(access("/sys/fs/selinux/status", R_OK)));
    char buf[128];
    int ok = !get_text("/sys/fs/selinux/enforce", buf, sizeof(buf));
    note("enforcing=%s", ok && buf[0] == '1' ? "yes" : ok && buf[0] == '0' ? "no" : "unknown");
    note("system_context_read=%d", !get_text("/proc/self/attr/current", buf, sizeof(buf)));
}

static pid_t start(char *const argv[], int output) {
    pid_t child = fork();
    if (child != 0) return child;
    if (dup2(output, STDOUT_FILENO) < 0 || dup2(output, STDERR_FILENO) < 0) _exit(124);
    char *const env[] = {"PATH=/system/bin", "ANDROID_ROOT=/system", "ANDROID_DATA=/data",
                        "LD_LIBRARY_PATH=/system/lib", "HOME=/", NULL};
    int manager = strcmp(argv[0], "/system/bin/servicemanager") == 0;
    if (manager) {
        if (setgroups(0, NULL) || setgid(1000) || setuid(1000) ||
            getuid() != 1000 || getgid() != 1000) _exit(125);
        manager_checks();
    }
    execve(argv[0], argv, env);
    int error = errno;
    if (manager) note("manager_exec=%s", access_result(-1));
    _exit(error == ENOENT ? 127 : 126);
}

/* Keep only pass flags and status codes, never copy Android process output. */
static int run(const char *name, char *const argv[], const char *expected) {
    int ends[2], status = 0;
    char result[4096] = {0};
    size_t used = 0;
    if (pipe2(ends, O_CLOEXEC) < 0) return 0;
    if (fcntl(ends[0], F_SETFL, O_NONBLOCK) < 0) {
        close(ends[0]); close(ends[1]); return 0;
    }
    pid_t child = start(argv, ends[1]);
    close(ends[1]);
    if (child <= 0) { close(ends[0]); return 0; }
    for (int t = 0; t < 60; ++t) {
        ssize_t n = read(ends[0], result + used, sizeof(result) - 1 - used);
        if (n > 0) used += n;
        if (waitpid(child, &status, WNOHANG) == child) {
            n = read(ends[0], result + used, sizeof(result) - 1 - used);
            if (n > 0) used += n;
            close(ends[0]);
            int ok = WIFEXITED(status) && WEXITSTATUS(status) == 0 &&
                     strstr(result, expected) != NULL;
            note("%s=%d status=%d", name, ok, status);
            return ok;
        }
        usleep(50000);
    }
    close(ends[0]);
    kill(child, SIGKILL);
    note("%s=timeout", name);
    return 0;
}

static int usb_attr(const char *name, const char *value) {
    char path[160];
    snprintf(path, sizeof(path), "/sys/class/android_usb/android0/%s", name);
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t count = write(fd, value, strlen(value));
    close(fd);
    return count == (ssize_t)strlen(value) ? 0 : -1;
}

/* An ephemeral descriptor exposes the test flags. No MTP server or ADB daemon. */
static int show_result(unsigned flags) {
    char label[48];
    snprintf(label, sizeof(label), "LQ11" RUN_TAG "%04X", flags);
    for (int i = 0; i < 40 && access("/sys/class/android_usb/android0/enable", F_OK); ++i)
        usleep(100000);
    if (usb_attr("idVendor", "18d1") || usb_attr("idProduct", "4ee1") ||
        usb_attr("iManufacturer", "LIQUID") || usb_attr("iProduct", label) ||
        usb_attr("iSerial", label) || usb_attr("functions", "mtp") ||
        usb_attr("enable", "1")) return 0;
    return 1;
}

static int log_socket(void) {
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    int passcred = 1;
    struct sockaddr_un addr = {.sun_family = AF_UNIX, .sun_path = "/dev/socket/logdw"};
    if (fd < 0) return -1;
    if (setsockopt(fd, SOL_SOCKET, SO_PASSCRED, &passcred, sizeof(passcred)) ||
        bind(fd, (struct sockaddr *)&addr, sizeof(addr)) ||
        chown(addr.sun_path, 1000, 1000) || chmod(addr.sun_path, 0600)) {
        close(fd);
        return -1;
    }
    return fd;
}

/* Old diagnostic bits 0..12, but only for complete manager datagrams.
 * Bit 13 requires the entire bionic denial phrase in a SINGLE record. */
static int manager_record(struct msghdr *msg, pid_t svc, const char *text, size_t n,
                          unsigned *mask) {
    static const char *const patterns[] = {
        "selinux_status_open", "self register", "context", "timerfd",
        "setupPolling", "not permitted", "Permission denied", "binder driver",
        "CANNOT LINK", "Failed to add", "getpidcon", "Check failed", "Fatal signal",
        "getentropy failed: Permission denied", "Binder driver", "Binder ioctl"
    };
    if (svc <= 0 || !n || (msg->msg_flags & (MSG_TRUNC | MSG_CTRUNC))) return 0;
    struct cmsghdr *c = CMSG_FIRSTHDR(msg);
    if (!c || c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_CREDENTIALS ||
        c->cmsg_len != CMSG_LEN(sizeof(struct ucred)) || c->cmsg_len > msg->msg_controllen ||
        CMSG_NXTHDR(msg, c)) return 0;
    struct ucred cred;
    memcpy(&cred, CMSG_DATA(c), sizeof(cred));
    if (cred.pid != svc || cred.uid != 1000 || cred.gid != 1000) return 0;
    for (unsigned j = 0; j < sizeof(patterns)/sizeof(patterns[0]); ++j)
        if (memmem(text, n, patterns[j], strlen(patterns[j]))) *mask |= 1u << j;
    return 1;
}

static void reasons(int fd, pid_t svc) {
    char text[4096];
    union { struct cmsghdr align; unsigned char bytes[CMSG_SPACE(sizeof(struct ucred))]; } control;
    unsigned mask = 0;
    int seen = 0, partial = 0;
    if (fd < 0) { note("manager_log=unavailable"); return; }
    for (int i = 0; i < 64; ++i) {
        struct iovec iov = {.iov_base = text, .iov_len = sizeof(text)};
        struct msghdr msg = {.msg_iov = &iov, .msg_iovlen = 1,
                             .msg_control = control.bytes, .msg_controllen = sizeof(control.bytes)};
        ssize_t n = recvmsg(fd, &msg, MSG_DONTWAIT);
        if (n < 0) { if (errno != EAGAIN) partial = 1; break; }
        if (i == 63 || (msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC))) partial = 1;
        seen |= manager_record(&msg, svc, text, (size_t)n, &mask);
    }
    note("manager_log=%s", partial ? "partial" : seen ? "seen" : "none");
    if (seen) note("manager_diag=%04X", mask);
}

static int test_manager(int logfd) {
    if (!entropy_ready()) { note("manager=unavailable"); return 0; }
    int sink = open("/dev/null", O_RDWR | O_CLOEXEC);
    if (sink < 0) { note("manager=sink_error"); return 0; }
    pid_t svc = start((char *[]) {"/system/bin/servicemanager", NULL}, sink);
    close(sink);
    if (svc <= 0) { note("manager=fork_error"); return 0; }
    sleep(1);
    int status, success = 0;
    pid_t state = waitpid(svc, &status, WNOHANG);
    if (state == 0) {
        success = run("service", (char *[]) {"/system/bin/service", "list", NULL}, "manager: [");
        state = waitpid(svc, &status, WNOHANG);
    }
    reasons(logfd, svc);
    if (state == svc) {
        note("manager_status=%d", status);
        if (WIFSIGNALED(status)) note("manager_signal=%d", WTERMSIG(status));
        if (WIFEXITED(status)) note("manager_exit=%d", WEXITSTATUS(status));
    } else if (state == 0) {
        kill(svc, SIGTERM);
        return success;
    } else note("manager=wait_error");
    return 0;
}

int main(void) {
    if (getpid() != 1) return 1;
    console = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    note("begin");
    if (mount("proc", "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL) ||
        mount("sysfs", "/sys", "sysfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL)) {
        note("mount=failed"); recover();
    }
    char data[4096];
    if (get_text("/proc/partitions", data, sizeof(data)) || strstr(data, "mmcblk") ||
        access("/sys/block/mmcblk0", F_OK) == 0 || errno != ENOENT ||
        access("/sys/class/mmc_host", F_OK) == 0 || errno != ENOENT) {
        note("storage=unexpected"); recover();
    }
    unsigned flags = 1;
    int sel = mount("selinuxfs", "/sys/fs/selinux", "selinuxfs",
                    MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
    note("selinuxfs=%d", sel == 0);
    int logfd = log_socket();
    int ver = binder("binder"), hw = binder("hwbinder"), vnd = binder("vndbinder");
    note("binder=%d hw=%d vnd=%d", ver, hw, vnd);
    if (ver == 8) flags |= 2;
    if (hw == 8 && vnd == 8) flags |= 4;
    if (run("sh", (char *[]) {"/system/bin/sh", "-c", "echo LQ$((6*5))", NULL}, "LQ30"))
        flags |= 8;
    if (run("toybox", (char *[]) {"/system/bin/toybox", "sha256sum", "/sample", NULL},
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"))
        flags |= 16;
    if (ver == 8) {
        if (chown("/dev/binder", 1000, 1000) || chmod("/dev/binder", 0660)) recover();
        struct stat st;
        note("binder_metadata=%d", !lstat("/dev/binder", &st) && S_ISCHR(st.st_mode) &&
             st.st_uid == 1000 && st.st_gid == 1000 && (st.st_mode & 07777) == 0660);
        note("urandom_metadata=%d", !lstat("/dev/urandom", &st) && S_ISCHR(st.st_mode) &&
             st.st_rdev == makedev(1, 9) && !st.st_uid && !st.st_gid && (st.st_mode & 07777) == 0600);
        if (test_manager(logfd)) flags |= 32;
    }
    if (logfd >= 0) close(logfd);
    if (!make_device("/sys/class/graphics/fb0/dev", "/dev/fb0")) {
        struct fb_var_screeninfo info;
        int fd = open("/dev/fb0", O_RDONLY | O_CLOEXEC);
        if (fd >= 0 && ioctl(fd, FBIOGET_VSCREENINFO, &info) == 0) {
            note("display=%ux%u", info.xres, info.yres);
            if (info.xres == 1920 && info.yres == 1080) flags |= 64;
        }
        if (fd >= 0) close(fd);
    }
    for (int i = 0; i < 32; ++i) {
        char path[128];
        snprintf(path, sizeof(path), "/sys/class/input/input%d/name", i);
        if (get_text(path, data, sizeof(data)) == 0 &&
            (strcasestr(data, "atmel") || strcasestr(data, "maxtouch"))) flags |= 128;
    }
    int usb = show_result(flags);
    note("flags=%04X usb=%d", flags, usb);
    sleep(17);
    note("done=%04X", flags);
#ifdef EXERCISE_DEADLINE
    note("waiting=deadline");
    for (;;) pause();
#else
    recover();
#endif
    return 0;
}
