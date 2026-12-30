/* RAM-only Android 12 binary test on LIQUID's proven no-MMC kernel. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/fb.h>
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
#ifndef EXPECTED_KERNEL
#define EXPECTED_KERNEL "3.4.113"
#endif
static int console = -1;
static void note(const char *format, ...) {
    char message[160];
    va_list args;
    va_start(args, format);
    vsnprintf(message, sizeof(message), format, args);
    va_end(args);
    if (console >= 0) dprintf(console, "<3>RAM12-" RUN_TAG " %s\n", message);
}
static void recover(void) {
    note("return=bootloader");
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART2, "bootloader");
    for (;;) pause();
}
static int text(const char *path, char *buf, size_t size) {
    int fd=open(path,O_RDONLY|O_CLOEXEC);
    if(fd<0)return -1;
    ssize_t n=read(fd,buf,size-1); close(fd);
    if(n<=0)return -1;
    buf[n]=0; return 0;
}
static int device(const char *source,const char *dest) {
    char buf[48]; unsigned a,b;
    if(text(source,buf,sizeof(buf))||sscanf(buf,"%u:%u",&a,&b)!=2)return -1;
    return mknod(dest,S_IFCHR|0600,makedev(a,b));
}
static int binder(const char *name) {
    char source[128],dest[80]; int version=-1;
    snprintf(source,sizeof(source),"/sys/class/misc/%s/dev",name);
    snprintf(dest,sizeof(dest),"/dev/%s",name);
    if(device(source,dest))return -1;
    int fd=open(dest,O_RDWR|O_CLOEXEC);
    if(fd<0)return -1;
    if(ioctl(fd,_IOWR('b',9,int),&version))version=-1;
    close(fd); return version;
}
static int run(const char *name,char *const argv[],const char *expected) {
    int ends[2]; if(pipe2(ends,O_NONBLOCK|O_CLOEXEC))return 0;
    int errors[2];
    if(pipe2(errors,O_NONBLOCK|O_CLOEXEC)){close(ends[0]);close(ends[1]);return 0;}
    pid_t child=fork();
    if(!child) {
        int nullfd=open("/dev/null",O_RDWR);
        if(nullfd<0||dup2(nullfd,0)<0||dup2(ends[1],1)<0||dup2(errors[1],2)<0)_exit(126);
        close(ends[0]); close(ends[1]);
        close(errors[0]); close(errors[1]);
        if(setgroups(0,NULL)||setgid(65534)||setuid(65534)||
           prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0))_exit(125);
        char *env[]={"PATH=/system/bin","ANDROID_ROOT=/system","ANDROID_DATA=/data",
                     "LD_LIBRARY_PATH=/system/lib",NULL};
        execve(argv[0],argv,env); _exit(127);
    }
    close(ends[1]);
    close(errors[1]);
    if(child<0){close(ends[0]);close(errors[0]);return 0;}
    char result[512]={0}; size_t used=0; int status=0;
    char diagnostic[1024]={0}; size_t error_used=0;
    for(int i=0;i<100;i++) {
        ssize_t n=read(ends[0],result+used,sizeof(result)-1-used);
        if(n>0)used+=(size_t)n;
        n=read(errors[0],diagnostic+error_used,sizeof(diagnostic)-1-error_used);
        if(n>0)error_used+=(size_t)n;
        if(waitpid(child,&status,WNOHANG)==child) {
            n=read(ends[0],result+used,sizeof(result)-1-used);
            if(n>0)used+=(size_t)n;
            n=read(errors[0],diagnostic+error_used,sizeof(diagnostic)-1-error_used);
            if(n>0)error_used+=(size_t)n;
            close(ends[0]);
            close(errors[0]);
            int matched=WIFEXITED(status)&&WEXITSTATUS(status)==0&&!strcmp(result,expected);
            note("command=%s exit=%d signal=%d match=%d bytes=%u",name,
                 WIFEXITED(status)?WEXITSTATUS(status):-1,
                 WIFSIGNALED(status)?WTERMSIG(status):0,matched,(unsigned)used);
            note("command=%s stderr_bytes=%u linkerconfig=%d",name,(unsigned)error_used,
                 strstr(diagnostic,"linkerconfig")!=NULL);
            return matched;
        }
        usleep(50000);
    }
    kill(child,SIGKILL); waitpid(child,&status,0); close(ends[0]);
    close(errors[0]);
    note("command=%s timeout=1",name); return 0;
}
static int absent(const char *path) {
    return access(path,F_OK)<0&&errno==ENOENT;
}
static int attr(const char *name,const char *value) {
    char path[160]; snprintf(path,sizeof(path),"/sys/class/android_usb/android0/%s",name);
    int fd=open(path,O_WRONLY|O_CLOEXEC); if(fd<0)return -1;
    ssize_t n=write(fd,value,strlen(value)); close(fd); return n==(ssize_t)strlen(value)?0:-1;
}
int main(void) {
    if(getpid()!=1)return 1;
    console=open("/dev/kmsg",O_WRONLY|O_CLOEXEC);
    note("begin");
    if(mount("proc","/proc","proc",MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)||
       mount("sysfs","/sys","sysfs",MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)) {
        note("mount=failed"); recover();
    }
    char buf[4096];
    if(text("/proc/partitions",buf,sizeof(buf))||strstr(buf,"mmcblk")||
       !absent("/sys/block/mmcblk0")||!absent("/sys/class/mmc_host")) {
        note("storage=unexpected"); recover();
    }
    unsigned flags=1;
    int ver=binder("binder"),hw=binder("hwbinder"),vnd=binder("vndbinder");
    note("binder=%d hw=%d vnd=%d",ver,hw,vnd);
    if(ver==8)flags|=2;
    if(hw==8&&vnd==8)flags|=4;
    if(run("sh",(char *[]){"/system/bin/sh","-c","echo LQ$((6*5))",NULL},"LQ30\n"))flags|=8;
    if(run("toybox",(char *[]){"/system/bin/toybox","id","-u",NULL},"65534\n"))flags|=16;
    struct utsname info;
    int kernel_ok=!uname(&info)&&!strncmp(info.release,EXPECTED_KERNEL,strlen(EXPECTED_KERNEL));
    note("kernel_expected=%s match=%d",EXPECTED_KERNEL,kernel_ok);
    if(kernel_ok)flags|=32;
    if(!device("/sys/class/graphics/fb0/dev","/dev/fb0")) {
        int fd=open("/dev/fb0",O_RDONLY|O_CLOEXEC); struct fb_var_screeninfo fb;
        if(fd>=0&&!ioctl(fd,FBIOGET_VSCREENINFO,&fb)) {
            note("display=%ux%u",fb.xres,fb.yres);
            if(fb.xres==1920&&fb.yres==1080)flags|=64;
        }
        if(fd>=0)close(fd);
    }
    for(int i=0;i<32;i++){
        char path[128]; snprintf(path,sizeof(path),"/sys/class/input/input%d/name",i);
        if(!text(path,buf,sizeof(buf))&&(strcasestr(buf,"atmel")||strcasestr(buf,"maxtouch")))flags|=128;
    }
    char label[48]; snprintf(label,sizeof(label),"LQ12" RUN_TAG "%04X",flags);
    for(int i=0;i<40&&access("/sys/class/android_usb/android0/enable",F_OK);i++)usleep(100000);
    int ok=!(attr("idVendor","18d1")||attr("idProduct","4ee1")||
             attr("iManufacturer","LIQUID")||attr("iProduct",label)||attr("iSerial",label)||
             attr("functions","mtp")||attr("enable","1"));
    note("flags=%04X usb=%d",flags,ok);
    sleep(22); recover();
}
