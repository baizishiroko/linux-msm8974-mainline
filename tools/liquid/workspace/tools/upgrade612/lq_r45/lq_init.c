#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/syscall.h>
#include <sys/xattr.h>
#include <linux/reboot.h>

static int log_fd = -1;
static int is_persistent = 0;
static char saved_cmdline[4096];

static void log_msg(const char *fmt, ...)
{
    char buf[768];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if (n > (int)sizeof(buf) - 1) n = (int)sizeof(buf) - 1;

    ssize_t u;
    u = write(STDOUT_FILENO, "LQ_R43 ", 7);
    u = write(STDOUT_FILENO, buf, (size_t)n);
    u = write(STDOUT_FILENO, "\n", 1);
    (void)u;

    int kfd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (kfd >= 0) {
        u = write(kfd, "LQ_R43 ", 7);
        u = write(kfd, buf, (size_t)n);
        u = write(kfd, "\n", 1);
        close(kfd);
    }
    if (log_fd >= 0) {
        u = write(log_fd, buf, (size_t)n);
        u = write(log_fd, "\n", 1);
        fsync(log_fd);
    }
}

static int cmdline_has(const char *token)
{
    char b[4096];
    int fd = open("/proc/cmdline", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    ssize_t n = read(fd, b, sizeof(b) - 1);
    close(fd);
    if (n <= 0) return 0;
    b[n] = '\0';
    return strstr(b, token) != NULL;
}

static void go_bootloader(void)
{
    log_msg("LQ_R43_FAIL rebooting to bootloader now");
    sync();
    sleep(1);
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART2, (void *)"bootloader");
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART, NULL);
    for (;;) pause();
}

static void fail_out(const char *what)
{
    log_msg("FAIL stage=%s errno=%d persistent=%d", what, errno, is_persistent);
    sync();
    if (!is_persistent)
        go_bootloader();
    log_msg("persistent mode: halting (no panic/reboot)");
    for (;;) sleep(60);
}

static void copy_xattr_label(int tfd, const char *ref_path)
{
    if (!ref_path) return;
    char xbuf[256];
    ssize_t xn = getxattr(ref_path, "security.selinux", xbuf, sizeof(xbuf));
    if (xn > 0) {
        int r = fsetxattr(tfd, "security.selinux", xbuf, (size_t)xn, 0);
        (void)r;
    }
}

static int patch_one(const char *dst, const char *src, mode_t mode,
                     const char *fallback_label_ref, uid_t def_uid, gid_t def_gid)
{
    struct stat st_dst, st_ref, st_src;
    int existed = (lstat(dst, &st_dst) == 0);
    if (existed && S_ISLNK(st_dst.st_mode)) {
        log_msg("ERR dst is symlink: %s", dst);
        return -1;
    }

    uid_t uid = existed ? st_dst.st_uid : def_uid;
    gid_t gid = existed ? st_dst.st_gid : def_gid;
    if (!existed && fallback_label_ref && stat(fallback_label_ref, &st_ref) == 0) {
        uid = st_ref.st_uid;
        gid = st_ref.st_gid;
    }

    char saved_label[256];
    ssize_t saved_xn = -1;
    if (existed) {
        saved_xn = getxattr(dst, "security.selinux", saved_label, sizeof(saved_label));
    } else if (fallback_label_ref) {
        saved_xn = getxattr(fallback_label_ref, "security.selinux", saved_label, sizeof(saved_label));
    }

    int sfd = open(src, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (sfd < 0) {
        log_msg("ERR open src %s errno=%d", src, errno);
        return -2;
    }
    if (fstat(sfd, &st_src) != 0 || st_src.st_size <= 0) {
        log_msg("ERR bad src %s", src);
        close(sfd);
        return -3;
    }

    int flags = O_WRONLY | O_CREAT | O_NOFOLLOW | O_CLOEXEC;
    if (existed) flags |= O_TRUNC;
    int tfd = open(dst, flags, mode);
    if (tfd < 0) {
        log_msg("ERR open dst %s errno=%d", dst, errno);
        close(sfd);
        return -4;
    }

    char buf[16384];
    ssize_t n;
    int rc = 0;
    while ((n = read(sfd, buf, sizeof(buf))) > 0) {
        ssize_t off = 0;
        while (off < n) {
            ssize_t w = write(tfd, buf + off, (size_t)(n - off));
            if (w <= 0) { rc = -5; break; }
            off += w;
        }
        if (rc) break;
    }
    if (n < 0) rc = -5;

    if (saved_xn > 0)
        fsetxattr(tfd, "security.selinux", saved_label, (size_t)saved_xn, 0);
    else
        copy_xattr_label(tfd, fallback_label_ref);
    if (fchown(tfd, uid, gid) != 0) rc = -8;
    if (fchmod(tfd, mode) != 0) rc = -9;
    if (fsync(tfd) != 0) rc = -6;
    close(sfd);
    close(tfd);

    struct stat st_after;
    if (stat(dst, &st_after) != 0 || st_after.st_size != st_src.st_size) {
        log_msg("ERR size mismatch %s", dst);
        return -7;
    }
    log_msg("patched %s size=%lld mode=%o uid=%u gid=%u existed=%d rc=%d",
            dst, (long long)st_after.st_size, (unsigned)(mode & 0777),
            (unsigned)uid, (unsigned)gid, existed, rc);
    return rc;
}

static int mount_root_ro_retry(const char *dev, const char *mp)
{
    mkdir(mp, 0755);
    for (int i = 0; i < 40; i++) {
        if (mount(dev, mp, "ext4", MS_RDONLY | MS_SILENT, "noload") == 0)
            return 0;
        if (i > 10) {
            if (mount(dev, mp, "ext4", MS_RDONLY | MS_SILENT, NULL) == 0)
                return 0;
        }
        usleep(250000);
    }
    return -1;
}

int main(void)
{
    umask(0);
    mkdir("/dev", 0755);
    unlink("/dev/console"); mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1));
    unlink("/dev/null"); mknod("/dev/null", S_IFCHR | 0666, makedev(1, 3));
    unlink("/dev/kmsg"); mknod("/dev/kmsg", S_IFCHR | 0600, makedev(1, 11));

    mkdir("/proc", 0755);
    mount("proc", "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
    mkdir("/sys", 0755);
    mount("sysfs", "/sys", "sysfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);

    {
        int pfd0 = open("/proc/cmdline", O_RDONLY | O_CLOEXEC);
        if (pfd0 >= 0) {
            ssize_t rn = read(pfd0, saved_cmdline, sizeof(saved_cmdline) - 1);
            if (rn > 0) saved_cmdline[rn] = '\0';
            close(pfd0);
        }
    }
    is_persistent = cmdline_has("liquid_rescue.persistent=1");

    int cfd0 = open("/dev/console", O_RDWR | O_NOCTTY);
    if (cfd0 >= 0) {
        if (cfd0 != 0) dup2(cfd0, 0);
        if (cfd0 != 1) dup2(cfd0, 1);
        if (cfd0 != 2) dup2(cfd0, 2);
        if (cfd0 > 2) close(cfd0);
    }

    mkdir("/p15", 0755);
    if (mount("/dev/mmcblk0p15", "/p15", "ext4", 0, NULL) == 0) {
        log_fd = open("/p15/lq_r43_boot.log", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    }

    /* Ensure block device nodes exist using major numbers from /proc/partitions */
    {
        FILE *fp = fopen("/proc/partitions", "r");
        if (fp) {
            char line[256];
            while (fgets(line, sizeof(line), fp)) {
                unsigned int ma, mi;
                unsigned long long blocks;
                char name[64];
                if (sscanf(line, " %u %u %llu %63s", &ma, &mi, &blocks, name) == 4) {
                    char path[96];
                    if (!strcmp(name, "mmcblk0p12") || !strcmp(name, "mmcblk0p15")) {
                        snprintf(path, sizeof(path), "/dev/%s", name);
                        unlink(path);
                        mknod(path, S_IFBLK | 0600, makedev(ma, mi));
                        log_msg("mknod %s %u:%u", path, ma, mi);
                    }
                }
            }
            fclose(fp);
        }
    }
    /* Fallback: resolve by-name/system via /sys/dev/block and by-name symlink if mmcblk numbering differs */
    {
        struct stat st_p12;
        if (stat("/dev/mmcblk0p12", &st_p12) != 0) {
            for (int maj = 1; maj < 512; maj++) {
                char dname[64];
                snprintf(dname, sizeof(dname), "/sys/dev/block/%d:12/uevent", maj);
                int ufd = open(dname, O_RDONLY | O_CLOEXEC);
                if (ufd >= 0) {
                    char ub[512]; ssize_t un = read(ufd, ub, sizeof(ub)-1); close(ufd);
                    if (un > 0) { ub[un] = 0; if (strstr(ub, "DEVNAME=mmcblk0p12")) {
                        char np[96]; snprintf(np, sizeof(np), "/dev/mmcblk0p12");
                        unlink(np); mknod(np, S_IFBLK | 0600, makedev(maj, 12)); break;
                    } }
                }
            }
        }
    }
    log_msg("LQ_R43_INIT START persistent=%d", is_persistent);

    mkdir("/p12", 0755);
    int mrc = -1;
    for (int i = 0; i < 60; i++) {
        mrc = mount("/dev/mmcblk0p12", "/p12", "ext4", 0, NULL);
        if (mrc == 0) break;
        usleep(500000);
    }
    if (mrc != 0) {
        fail_out("mount_p12_rw");
        return 1;
    }

    int fails = 0;
    const char *sh_ref = "/p12/vendor/bin/liquid-usb-setup.sh";
    if (patch_one("/p12/system/etc/init/hw/init.usb.configfs.rc", "/stg_usb_rc", 0644,
                  "/p12/system/etc/init/hw/init.rc", 0, 0)) fails++;
    if (patch_one("/p12/vendor/bin/liquid-usb-setup.sh", "/stg_usb_sh", 0755,
                  sh_ref, 0, 0)) fails++;
    if (patch_one("/p12/vendor/bin/liquid-usb-guard.sh", "/stg_guard_sh", 0755,
                  sh_ref, 0, 0)) fails++;
    if (patch_one("/p12/vendor/bin/liquid-keepawake.sh", "/stg_ka_sh", 0755,
                  sh_ref, 0, 0)) fails++;
    if (patch_one("/p12/vendor/bin/liquid-serial-shell.sh", "/stg_ser_sh", 0755,
                  sh_ref, 0, 0)) fails++;
    if (patch_one("/p12/vendor/etc/init/liquid-msm8974.rc", "/stg_rc", 0644,
                  "/p12/vendor/etc/init/liquid-mesa.rc", 0, 0)) fails++;

    if (fails == 0) {
        const char *res = "r43_patch_status=OK\n";
        int rfd = open("/p12/lq_patch_result.txt", O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0644);
        if (rfd >= 0) {
            copy_xattr_label(rfd, "/p12/init.rc");
            ssize_t u = write(rfd, res, strlen(res));
            (void)u;
            fsync(rfd);
            close(rfd);
        }
    }

    sync();
    int urc = umount("/p12");
    if (urc != 0) {
        log_msg("WARN umount /p12 rc=%d errno=%d", urc, errno);
        umount2("/p12", MNT_DETACH);
    }
    sync();
    log_msg("patch pass done fails=%d", fails);

    if (umount("/sys") != 0) umount2("/sys", MNT_DETACH);

    if (fails != 0 && !is_persistent) {
        if (log_fd >= 0) { fsync(log_fd); close(log_fd); log_fd = -1; }
        if (umount("/p15") != 0) umount2("/p15", MNT_DETACH);
        fail_out("patch_files_failed");
        return 1;
    }

    if (mount_root_ro_retry("/dev/mmcblk0p12", "/root") != 0) {
        if (log_fd >= 0) { fsync(log_fd); close(log_fd); log_fd = -1; }
        if (umount("/p15") != 0) umount2("/p15", MNT_DETACH);
        fail_out("mount_root_ro");
        return 1;
    }
    log_msg("mounted /dev/mmcblk0p12 ro at /root");

    if (log_fd >= 0) { fsync(log_fd); close(log_fd); log_fd = -1; }
    if (umount("/p15") != 0) umount2("/p15", MNT_DETACH);
    sync();

    /* Mirror kernel prepare_namespace(): move /root to /, chroot("."), keep /proc /sys /dev.
     * Do NOT unmount /proc before exec so lqram/USB status readers and Android FirstStage see it;
     * init's SecondStageMain mounts/verifies its own pseudo-filesystems over them safely. */
    mkdir("/root/proc", 0755);
    mkdir("/root/sys", 0755);
    if (mount("proc", "/root/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL) != 0)
        log_msg("WARN mount /root/proc errno=%d", errno);
    if (mount("sysfs", "/root/sys", "sysfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL) != 0)
        log_msg("WARN mount /root/sys errno=%d", errno);
    if (mount("devtmpfs", "/root/dev", "devtmpfs", MS_SILENT, NULL) != 0) {
        log_msg("WARN devtmpfs on /root/dev errno=%d, moving /dev", errno);
        if (mount("/dev", "/root/dev", NULL, MS_MOVE, NULL) != 0)
            log_msg("WARN MS_MOVE /dev errno=%d", errno);
    }
    if (chdir("/root") != 0) fail_out("chdir_root");
    if (mount(".", "/", NULL, MS_MOVE, NULL) != 0) fail_out("ms_move_root");
    if (chroot(".") != 0) fail_out("chroot_dot");
    if (chdir("/") != 0) fail_out("chdir_slash");

    mkdir("/dev", 0755);
    int cfd = open("/dev/console", O_RDWR | O_NOCTTY);
    if (cfd >= 0) {
        dup2(cfd, 0);
        dup2(cfd, 1);
        dup2(cfd, 2);
        if (cfd > 2) close(cfd);
    } else {
        log_msg("WARN open /dev/console after chroot errno=%d", errno);
    }

    log_msg("LQ_R43_SWITCHROOT OK execve /init");
    sync();
    char *argv_init[] = { (char *)"/init", NULL };
    char *envp_init[] = {
        (char *)"HOME=/",
        (char *)"TERM=linux",
        (char *)"PATH=/sbin:/system/bin:/system/xbin",
        (char *)"ANDROID_ROOT=/system",
        (char *)"ANDROID_DATA=/data",
        NULL
    };
    execve("/init", argv_init, envp_init);

    log_msg("execve /init failed errno=%d", errno);
    fail_out("execve_init");
    return 1;
}
