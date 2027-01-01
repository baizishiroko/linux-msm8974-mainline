#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <sys/xattr.h>
#include <linux/reboot.h>

static int log_fd = -1;

static void log_both(const char *msg)
{
    int kfd;
    ssize_t unused;
    unused = write(STDOUT_FILENO, msg, strlen(msg));
    unused = write(STDOUT_FILENO, "\n", 1);
    kfd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (kfd >= 0) {
        unused = write(kfd, "LQ_R43_PATCH ", 13);
        unused = write(kfd, msg, strlen(msg));
        unused = write(kfd, "\n", 1);
        close(kfd);
    }
    if (log_fd >= 0) {
        unused = write(log_fd, msg, strlen(msg));
        unused = write(log_fd, "\n", 1);
        fsync(log_fd);
    }
}

static void copy_label(const char *dst, const char *ref_hint)
{
    char xbuf[256];
    ssize_t xn = getxattr(ref_hint, "security.selinux", xbuf, sizeof(xbuf));
    if (xn > 0)
        setxattr(dst, "security.selinux", xbuf, xn, 0);
}

static int replace_inplace(const char *dst, const char *src, mode_t mode, const char *label_ref)
{
    int sfd = open(src, O_RDONLY | O_NOFOLLOW);
    if (sfd < 0) {
        char m[256];
        snprintf(m, sizeof(m), "ERR open src %s errno=%d", src, errno);
        log_both(m);
        return -1;
    }
    struct stat st_ref;
    int have_ref = (label_ref && stat(label_ref, &st_ref) == 0);
    int existed = (access(dst, F_OK) == 0);
    int tfd = open(dst, O_WRONLY | O_CREAT | O_NOFOLLOW | O_TRUNC, mode);
    if (tfd < 0) {
        char m[256];
        snprintf(m, sizeof(m), "ERR open dst %s errno=%d", dst, errno);
        close(sfd);
        log_both(m);
        return -2;
    }
    if (!existed && label_ref)
        copy_label(dst, label_ref);

    char buf[16384];
    ssize_t n;
    int rc = 0;
    while ((n = read(sfd, buf, sizeof(buf))) > 0) {
        ssize_t off = 0;
        while (off < n) {
            ssize_t w = write(tfd, buf + off, n - off);
            if (w <= 0) { rc = -4; break; }
            off += w;
        }
        if (rc) break;
    }
    fchmod(tfd, mode);
    if (have_ref)
        fchown(tfd, st_ref.st_uid, st_ref.st_gid);
    if (fsync(tfd) != 0) rc = -5;
    close(sfd);
    close(tfd);

    char line[512];
    if (rc == 0) {
        struct stat st2;
        stat(dst, &st2);
        snprintf(line, sizeof(line), "OK %s size=%lld mode=%o existed=%d",
                 dst, (long long)st2.st_size, (unsigned)(mode & 0777), existed);
    } else {
        snprintf(line, sizeof(line), "ERR write %s rc=%d", dst, rc);
    }
    log_both(line);
    return rc;
}

static void __attribute__((noreturn)) go_bootloader(void)
{
    log_both("REBOOTING TO BOOTLOADER NOW");
    sync();
    sleep(1);
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART2, (void *)"bootloader");
    log_both("restart2 failed, trying CMD_RESTART");
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART, NULL);
    for (;;) pause();
}

int main(void)
{
    mkdir("/proc", 0755);
    mount("proc", "/proc", "proc", 0, NULL);
    mkdir("/sys", 0755);
    mount("sysfs", "/sys", "sysfs", 0, NULL);
    mkdir("/dev", 0755);
    mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1));
    mknod("/dev/null", S_IFCHR | 0666, makedev(1, 3));
    mknod("/dev/mmcblk0p12", S_IFBLK | 0600, makedev(179, 12));
    mknod("/dev/mmcblk0p15", S_IFBLK | 0600, makedev(179, 15));

    mkdir("/p15", 0755);
    int m15 = -1;
    for (int i = 0; i < 20; i++) {
        m15 = mount("/dev/mmcblk0p15", "/p15", "ext4", 0, NULL);
        if (m15 == 0) break;
        usleep(250000);
    }
    if (m15 == 0) {
        log_fd = open("/p15/lq_r43_patch.log", O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (log_fd >= 0) fchmod(log_fd, 0644);
    }
    log_both("LQ_R43_PATCH START");

    mkdir("/p12", 0755);
    int mrc = -1;
    for (int i = 0; i < 30; i++) {
        mrc = mount("/dev/mmcblk0p12", "/p12", "ext4", 0, NULL);
        if (mrc == 0) break;
        usleep(500000);
    }
    char mline[160];
    snprintf(mline, sizeof(mline), "mount p12 rc=%d errno=%d m15=%d", mrc, errno, m15);
    log_both(mline);

    int fails = 0;
    if (mrc == 0) {
        const char *sh_label = "/p12/vendor/bin/liquid-usb-setup.sh";
        if (replace_inplace("/p12/system/etc/init/hw/init.usb.configfs.rc", "/stg_usb_rc", 0644, NULL)) fails++;
        if (replace_inplace("/p12/vendor/bin/liquid-usb-setup.sh", "/stg_usb_sh", 0755, sh_label)) fails++;
        if (replace_inplace("/p12/vendor/bin/liquid-keepawake.sh", "/stg_ka_sh", 0755, sh_label)) fails++;
        if (replace_inplace("/p12/vendor/bin/liquid-serial-shell.sh", "/stg_ser_sh", 0755, sh_label)) fails++;
        if (replace_inplace("/p12/vendor/etc/init/liquid-msm8974.rc", "/stg_rc", 0644, NULL)) fails++;

        const char *res =
            "r43_patch_status=OK\n"
            "files=init.usb.configfs.rc,liquid-usb-setup.sh,liquid-keepawake.sh,liquid-serial-shell.sh,liquid-msm8974.rc\n";
        int rfd = open("/p12/lq_patch_result.txt", O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (rfd >= 0) {
            copy_label("/p12/lq_patch_result.txt", "/p12/init.rc");
            write(rfd, res, strlen(res));
            fsync(rfd);
            close(rfd);
        }
        sync();
        int urc = umount("/p12");
        snprintf(mline, sizeof(mline), "p12 umount rc=%d errno=%d", urc, errno);
        log_both(mline);
    }
    char fin[128];
    snprintf(fin, sizeof(fin), "LQ_R43_PATCH FINISH fails=%d", fails);
    log_both(fin);
    sync();
    if (m15 == 0) {
        if (umount("/p15") != 0) umount2("/p15", MNT_DETACH);
    }
    sync();
    go_bootloader();
}