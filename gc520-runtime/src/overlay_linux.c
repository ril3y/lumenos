/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "overlay.h"
#include "../qualified/decoded/decoded.h"
#include <errno.h>
#include <limits.h>
#include <sys/ioctl.h>
#include <sys/mman.h>

/* Keep the qualified adapter snapshot unchanged. This engineering extension
 * permits only private static-layer allocation/upload, never scanout mapping. */
static int layer_open(void *u,const char *path)
{return ld_linux_ops()->open_render(u,path);}
static int layer_close(void *u,int fd)
{return ld_linux_ops()->close_fd(u,fd);}
static int layer_request(void *u,int fd,unsigned long op,void *arg)
{
 if(op==DRM_IOCTL_ETNAVIV_GEM_NEW || op==DRM_IOCTL_ETNAVIV_GEM_INFO ||
    op==DRM_IOCTL_ETNAVIV_GEM_CPU_PREP || op==DRM_IOCTL_ETNAVIV_GEM_CPU_FINI)return ioctl(fd,op,arg)<0?-errno:0;
 return ld_linux_ops()->request(u,fd,op,arg);
}
static int layer_map(void *u,int fd,uint64_t offset,size_t n,void **out)
{
 (void)u;
 if(!out || !n || n>9u*1024u*1024u || offset%4096u || offset>(uint64_t)INT64_MAX-n)return -EINVAL;
 *out=mmap(NULL,n,PROT_READ|PROT_WRITE,MAP_SHARED,fd,(off_t)offset);
 if(*out==MAP_FAILED){*out=NULL;return -errno;}return 0;
}
static int layer_unmap(void *u,void *p,size_t n)
{(void)u;if(!p || !n || n>9u*1024u*1024u)return -EINVAL;return munmap(p,n)?-errno:0;}
static int layer_now(void *u,uint64_t *out)
{return ld_linux_ops()->now_ns(u,out);}
static int layer_wait(void *u,int fd,uint64_t deadline)
{return ld_linux_ops()->wait_fd(u,fd,deadline);}
const struct lt_ops *gp_overlay_linux_ops(void)
{
 static const struct lt_ops ops={NULL,layer_open,layer_close,layer_request,layer_map,layer_unmap,layer_now,layer_wait,NULL};
 return &ops;
}
