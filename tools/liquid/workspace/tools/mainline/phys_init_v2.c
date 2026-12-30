/* RAM-only Android 12 binary probe for Linux 6.12 on LIQUID. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/reboot.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef RUN_TAG
#error RUN_TAG required
#endif

static int kmsg = -1;

static void note(const char *fmt, ...)
{
	char buf[256];
	va_list ap;
	int n;

	va_start(ap, fmt);
	n = vsnprintf(buf, sizeof(buf) - 2, fmt, ap);
	va_end(ap);
	if (n < 0)
		return;
	if (n > (int)sizeof(buf) - 2)
		n = sizeof(buf) - 2;
	buf[n++] = '\n';
	if (kmsg < 0)
		kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
	if (kmsg >= 0) {
		/* prepend KERN_WARNING priority so it is never filtered */
		{
			static const char pfx[] = "<4>RAM62V2-" RUN_TAG " ";
			write(kmsg, pfx, sizeof(pfx) - 1);
		}
		write(kmsg, buf, n);
	}
}

static void raw_kmsg(const char *s)
{
	if (kmsg < 0)
		kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
	if (kmsg >= 0)
		write(kmsg, s, strlen(s));
}

static int text(const char *path, char *buf, size_t size)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	ssize_t n;

	if (fd < 0)
		return -1;
	n = read(fd, buf, size - 1);
	close(fd);
	if (n <= 0)
		return -1;
	buf[n] = 0;
	return 0;
}

static int binder_ver(const char *path)
{
	int fd = open(path, O_RDWR | O_CLOEXEC);
	int version = -1;

	if (fd < 0)
		return -errno;
	if (ioctl(fd, _IOWR('b', 9, int), &version))
		version = -errno;
	close(fd);
	return version;
}

static int run_cmd(const char *name, char *const argv[], const char *expected)
{
	int out_p[2], err_p[2];
	pid_t child;
	char out[1024] = {0}, err[1024] = {0};
	size_t ou = 0, eu = 0;
	int status = 0, i;

	if (pipe2(out_p, O_CLOEXEC) || pipe2(err_p, O_CLOEXEC))
		return 0;
	child = fork();
	if (child == 0) {
		int devnull = open("/dev/null", O_RDONLY);
		if (devnull >= 0)
			dup2(devnull, 0);
		dup2(out_p[1], 1);
		dup2(err_p[1], 2);
		close(out_p[0]); close(out_p[1]);
		close(err_p[0]); close(err_p[1]);
		if (setgroups(0, NULL) || setgid(65534) || setuid(65534) ||
		    prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0))
			_exit(125);
		char *env[] = {"PATH=/system/bin", "ANDROID_ROOT=/system",
			       "ANDROID_DATA=/data", "LD_LIBRARY_PATH=/system/lib", NULL};
		execve(argv[0], argv, env);
		_exit(127);
	}
	close(out_p[1]);
	close(err_p[1]);
	if (child < 0) {
		close(out_p[0]); close(err_p[0]);
		return 0;
	}
	/* Blocking read with parent poll-free bounded loop using WNOHANG + nonblock */
	for (i = 0; i < 100; i++) {
		int fl = fcntl(out_p[0], F_GETFL);
		fcntl(out_p[0], F_SETFL, fl | O_NONBLOCK);
		fl = fcntl(err_p[0], F_GETFL);
		fcntl(err_p[0], F_SETFL, fl | O_NONBLOCK);
		ssize_t n;
		while (ou < sizeof(out) - 1 && (n = read(out_p[0], out + ou, sizeof(out) - 1 - ou)) > 0)
			ou += n;
		while (eu < sizeof(err) - 1 && (n = read(err_p[0], err + eu, sizeof(err) - 1 - eu)) > 0)
			eu += n;
		pid_t r = waitpid(child, &status, WNOHANG);
		if (r == child) {
			while (ou < sizeof(out) - 1 && (n = read(out_p[0], out + ou, sizeof(out) - 1 - ou)) > 0)
				ou += n;
			while (eu < sizeof(err) - 1 && (n = read(err_p[0], err + eu, sizeof(err) - 1 - eu)) > 0)
				eu += n;
			out[ou] = 0; err[eu] = 0;
			int matched = WIFEXITED(status) && WEXITSTATUS(status) == 0 &&
				      !strcmp(out, expected);
			note("cmd=%s exit=%d sig=%d match=%d out_len=%u err_len=%u",
			     name, WIFEXITED(status) ? WEXITSTATUS(status) : -1,
			     WIFSIGNALED(status) ? WTERMSIG(status) : 0, matched,
			     (unsigned)ou, (unsigned)eu);
			if (!matched && ou) {
				char hex[700];
				int k, pos = 0;
				for (k = 0; k < (int)ou && k < 48 && pos < (int)sizeof(hex) - 4; k++)
					pos += snprintf(hex + pos, sizeof(hex) - pos, "%02x", (unsigned char)out[k]);
				hex[pos] = 0;
				note("cmd=%s out_hex=%s", name, hex);
			}
			if (eu) {
				char hex[700];
				int k, pos = 0;
				for (k = 0; k < (int)eu && k < 48 && pos < (int)sizeof(hex) - 4; k++)
					pos += snprintf(hex + pos, sizeof(hex) - pos, "%02x", (unsigned char)err[k]);
				hex[pos] = 0;
				note("cmd=%s err_hex=%s", name, hex);
			}
			close(out_p[0]); close(err_p[0]);
			return matched;
		}
		usleep(50000);
	}
	kill(child, SIGKILL);
	waitpid(child, &status, 0);
	close(out_p[0]); close(err_p[0]);
	note("cmd=%s timeout=1", name);
	return 0;
}

int main(void)
{
	char buf[4096];
	struct utsname uts;
	int passes = 0;

	if (getpid() != 1)
		return 1;
	mkdir("/dev", 0755);
	mkdir("/proc", 0755);
	mkdir("/sys", 0755);
	mount("devtmpfs", "/dev", "devtmpfs", MS_NOSUID, NULL);
	mount("proc", "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
	mount("sysfs", "/sys", "sysfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
	kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);

	note("begin pid1 running");
	if (!text("/proc/partitions", buf, sizeof(buf))) {
		int has_mmc = strstr(buf, "mmcblk") != NULL;
		note("partitions_mmc=%d", has_mmc);
		if (!has_mmc)
			passes++;
	}
	if (!access("/dev/binder", F_OK))
		note("binder_dev=present ver=%d", binder_ver("/dev/binder"));
	else
		note("binder_dev=missing");
	note("hwbinder ver=%d vndbinder ver=%d",
	     binder_ver("/dev/hwbinder"), binder_ver("/dev/vndbinder"));

	if (run_cmd("sh", (char *[]){"/system/bin/sh", "-c", "echo LQ$((6*5))", NULL}, "LQ30\n"))
		passes++;
	if (run_cmd("toybox", (char *[]){"/system/bin/toybox", "id", "-u", NULL}, "65534\n"))
		passes++;
	if (!uname(&uts))
		note("uname release=%s machine=%s", uts.release, uts.machine);
	note("passes=%d/4 done", passes);

	/* Give USB serial console a moment to flush, then request bootloader reboot. */
	sync();
	sleep(3);
	raw_kmsg("<4>LIQUID62: PID1 finished tests, requesting reboot to bootloader\n");
	syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
		LINUX_REBOOT_CMD_RESTART2, "bootloader");
	note("reboot syscall returned errno=%d", errno);
	for (;;)
		pause();
}
