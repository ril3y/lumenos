/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "native.h"
#include "drm_nodes.h"
#include "linux/dma-buf.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <string.h>
static int owner_request(struct lm_context *c,unsigned long op,void *arg)
{return c->owner.request(c->owner.user,c->owner_fd,op,arg);}
int lx_owner_prepare(struct lm_context *c,struct lm_result *r)
{
 struct lp_context *g=&c->gpu;struct drm_get_cap cap={DRM_CAP_DUMB_BUFFER,0};
 struct drm_version version={0};char name[32]={0};struct drm_prime_handle exported={0};
 struct drm_mode_map_dumb owner_map={0};int e;
 r->stage=3;c->owner_fd=c->owner.open(c->owner.user,GP_LCDIF_NODE);if(c->owner_fd<0){e=c->owner_fd;c->owner_fd=-1;return e;}
 r->stage=4;version.name=name;version.name_len=sizeof(name);e=owner_request(c,DRM_IOCTL_VERSION,&version);if(e)return e;
 if(version.name_len!=9 || memcmp(name,"mxsfb-drm",9)){e=-ENODEV;return e;}
 r->stage=5;e=owner_request(c,DRM_IOCTL_GET_CAP,&cap);if(e)return e;if(cap.value!=1){e=-ENOTSUP;return e;}
 r->stage=6;r->allocation=(struct drm_mode_create_dumb){.width=1920,.height=1081,.bpp=32};
 e=owner_request(c,DRM_IOCTL_MODE_CREATE_DUMB,&r->allocation);if(e)return e;
 /* Retain a returned handle before checking any other fields, so a rejected
  * allocation still gets private-owner cleanup. Logical size is NOT GEM size. */
 c->owner_handle=r->allocation.handle;if(c->owner_handle)++r->owner_allocations;
 if(!c->owner_handle || r->allocation.width!=1920 || r->allocation.height!=1081 || r->allocation.bpp!=32 ||
    r->allocation.pitch!=7680 || r->allocation.size!=LM_LOGICAL_BYTES || r->allocation.flags){e=-ENOTSUP;return e;}
 r->stage=7;exported.handle=c->owner_handle;exported.flags=DRM_CLOEXEC|DRM_RDWR;exported.fd=-1;
 e=owner_request(c,DRM_IOCTL_PRIME_HANDLE_TO_FD,&exported);if(e)return e;
 if(exported.fd<0 || exported.fd==c->owner_fd || exported.fd==g->fd){e=-EPROTO;return e;}
 c->export_fd=exported.fd;++r->prime_exports;
 r->stage=8;e=c->owner.extent(c->owner.user,c->export_fd,&r->fd_bytes,&r->storage_device,&r->storage_inode);if(e)return e;
 if(r->fd_bytes!=LM_TARGET_BYTES || !r->storage_inode){e=-ENOTSUP;return e;}
 r->stage=9;owner_map.handle=c->owner_handle;e=owner_request(c,DRM_IOCTL_MODE_MAP_DUMB,&owner_map);if(e)return e;
 if(owner_map.offset%4096u || owner_map.offset>(uint64_t)INT64_MAX-LM_TARGET_BYTES){e=-EINVAL;return e;}
 e=c->owner.map(c->owner.user,c->owner_fd,owner_map.offset,LM_TARGET_BYTES,&c->owner_map);if(e)return e;
 if(!c->owner_map){e=-EFAULT;return e;}++r->owner_mappings;
 r->stage=10;e=c->owner.sync(c->owner.user,c->export_fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);if(e)return e;++r->write_start;
 memset(c->owner_map,0,LM_TARGET_BYTES);c->owner.barrier(c->owner.user);
 r->stage=11;e=c->owner.sync(c->owner.user,c->export_fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);if(e)return e;++r->write_end;
 return 0;
}
