// SPDX-License-Identifier: GPL-2.0-only
/* Android 12 LIQUID single-buffer gralloc: shared linear storage for FD330. */
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <msm_drm.h>

/* The legacy module maps the returned fd from offset zero and copies
 * the completed client target to fb0. Use WC rather than a cached heap:
 * this module has no DMA_BUF_IOCTL_SYNC hooks on CPU lock/unlock.
 */
int lq_dma_create_region(const char *name, size_t size)
{
	struct drm_msm_gem_new bo = { .size = size, .flags = MSM_BO_WC };
	struct drm_prime_handle prime = { .flags = DRM_CLOEXEC | DRM_RDWR };
	int dev, err;

	if (!name || strcmp(name, "gralloc-buffer") || !size) {
		errno = EINVAL;
		return -1;
	}
	dev = open("/dev/dri/renderD128", O_RDWR | O_CLOEXEC);
	if (dev < 0)
		return -1;
	if (ioctl(dev, DRM_IOCTL_MSM_GEM_NEW, &bo))
		goto fail;
	prime.handle = bo.handle;
	if (ioctl(dev, DRM_IOCTL_PRIME_HANDLE_TO_FD, &prime))
		goto fail;
	/* Export holds an independent reference; release this file's GEM handle. */
	close(dev);
	return prime.fd;
fail:
	err = errno;
	close(dev);
	errno = err;
	return -1;
}
