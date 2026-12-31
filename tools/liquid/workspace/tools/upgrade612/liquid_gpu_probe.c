// SPDX-License-Identifier: GPL-2.0-only
/* LIQUID ARM32 Android 12: test the DRM render node and EGL independently. */
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include <drm/msm_drm.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static int query(int fd, unsigned int key, const char *label, uint64_t *value)
{
	struct drm_msm_param p = { .pipe = MSM_PIPE_3D0, .param = key };

	if (ioctl(fd, DRM_IOCTL_MSM_GET_PARAM, &p)) {
		perror(label);
		return 1;
	}
	*value = p.value;
	printf("%s=%" PRIu64 "\n", label, *value);
	return 0;
}

static int probe_drm(int fd)
{
	struct drm_msm_gem_new bo = { .size = 4096, .flags = MSM_BO_WC };
	struct drm_msm_gem_info info = { .info = MSM_INFO_GET_IOVA };
	uint64_t id, chip, bytes, hz;

	if (query(fd, MSM_PARAM_GPU_ID, "gpu_id", &id) ||
	    query(fd, MSM_PARAM_CHIP_ID, "chip_id", &chip) ||
	    query(fd, MSM_PARAM_GMEM_SIZE, "gmem", &bytes) ||
	    query(fd, MSM_PARAM_MAX_FREQ, "max_hz", &hz))
		return 1;
	if (id != 330 || chip != 0x03030001 || bytes != 1048576 || !hz)
		return 1;
	if (ioctl(fd, DRM_IOCTL_MSM_GEM_NEW, &bo)) {
		perror("gem_new");
		return 1;
	}
	info.handle = bo.handle;
	if (ioctl(fd, DRM_IOCTL_MSM_GEM_INFO, &info)) {
		perror("gem_iova");
		return 1;
	}
	puts("LIQUID_A330_GEM_OK");
	return 0;
}

static int probe_egl(void)
{
	const EGLint attrs[] = { EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
		EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_RED_SIZE, 8,
		EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_NONE };
	const EGLint size[] = { EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE };
	const EGLint es[] = { EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE };
	EGLDisplay dpy = eglGetDisplay(EGL_DEFAULT_DISPLAY);
	EGLContext ctx;
	EGLSurface surface;
	EGLConfig cfg;
	EGLint count;
	GLubyte pixel[4] = { 0 };
	int result = 1;

	if (!eglInitialize(dpy, NULL, NULL) ||
	    !eglChooseConfig(dpy, attrs, &cfg, 1, &count) || count != 1)
		goto end;
	ctx = eglCreateContext(dpy, cfg, EGL_NO_CONTEXT, es);
	surface = eglCreatePbufferSurface(dpy, cfg, size);
	if (ctx != EGL_NO_CONTEXT && surface != EGL_NO_SURFACE &&
	    eglMakeCurrent(dpy, surface, surface, ctx)) {
		printf("renderer=%s\n", glGetString(GL_RENDERER));
		glClearColor(0.25f, 0.5f, 1, 1);
		glClear(GL_COLOR_BUFFER_BIT);
		glReadPixels(8, 8, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
		if (glGetError() == GL_NO_ERROR && pixel[0] >= 63 && pixel[0] <= 64 &&
		    pixel[1] >= 127 && pixel[1] <= 128 && pixel[2] == 255) {
			puts("LIQUID_EGL_READBACK_OK");
			result = 0;
		}
		eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
	}
	if (surface != EGL_NO_SURFACE)
		eglDestroySurface(dpy, surface);
	if (ctx != EGL_NO_CONTEXT)
		eglDestroyContext(dpy, ctx);
end:
	if (result)
		fprintf(stderr, "EGL/readback failed (0x%x)\n", eglGetError());
	eglTerminate(dpy);
	return result;
}

int main(int argc, char **argv)
{
	int fd, result;

	if (argc == 2 && !strcmp(argv[1], "--egl"))
		return probe_egl();
	fd = open("/dev/dri/renderD128", O_RDWR | O_CLOEXEC);
	if (fd < 0) {
		perror("renderD128");
		return 1;
	}
	result = probe_drm(fd);
	close(fd);
	return result;
}
