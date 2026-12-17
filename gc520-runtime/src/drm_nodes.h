/* SPDX-License-Identifier: MIT */
#ifndef GP_DRM_NODES_H
#define GP_DRM_NODES_H
#include <stddef.h>
#define GP_LCDIF_NODE "/dev/dri/by-path/platform-32e00000.lcdif-card"
#define GP_ETNAVIV_RENDER "etnaviv"
enum gp_drm_role { GP_DRM_LCDIF, GP_DRM_RENDER };
/* Internal provider seam: production wrappers always use the real fixed roots. */
int gp_drm_select_at(const char *, const char *, enum gp_drm_role, char *, size_t);
int gp_drm_open(enum gp_drm_role);
int gp_drm_check_fd(int, enum gp_drm_role);
#endif
