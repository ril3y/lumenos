/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "mxsfb.h"
#include "drm_nodes.h"
#include "linux/dma-buf.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
static int node(int fd)
{return gp_drm_check_fd(fd,GP_DRM_LCDIF)==0;}
static int open_owner(void *user,const char *path)
{
 (void)user;if(!path || strcmp(path,GP_LCDIF_NODE))return -EINVAL;
 return gp_drm_open(GP_DRM_LCDIF);
}
static int request_owner(void *user,int fd,unsigned long op,void *arg)
{
 (void)user;
 /* Never SET/DROP_MASTER, ADDFB, GETFB, ATOMIC, SETCRTC, SETPLANE, PAGE_FLIP,
  * leases or framebuffer/connector mutations. Only private allocation/export. */
 if(op!=DRM_IOCTL_VERSION && op!=DRM_IOCTL_GET_CAP && op!=DRM_IOCTL_MODE_CREATE_DUMB &&
    op!=DRM_IOCTL_MODE_MAP_DUMB && op!=DRM_IOCTL_MODE_DESTROY_DUMB && op!=DRM_IOCTL_PRIME_HANDLE_TO_FD)return -ENOTSUP;
 if(!node(fd))return -ENODEV;
 return ioctl(fd,op,arg)<0?-errno:0;
}
static int map_owner(void *user,int fd,uint64_t offset,size_t bytes,void **out)
{
 void *map;(void)user;*out=NULL;
 if(!node(fd) || bytes!=LM_TARGET_BYTES || offset%4096u || offset>(uint64_t)INT64_MAX-LM_TARGET_BYTES)return -EINVAL;
 map=mmap(NULL,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,fd,(off_t)offset);if(map==MAP_FAILED)return -errno;
 if(!map){int e=munmap(map,bytes);return e?-errno:-EFAULT;}*out=map;return 0;
}
static int unmap_owner(void *user,void *map,size_t bytes)
{(void)user;if(!map || bytes!=LM_TARGET_BYTES)return -EINVAL;return munmap(map,bytes)?-errno:0;}
static int close_owner(void *user,int fd){(void)user;return close(fd)?-errno:0;}
static int extent(void *user,int fd,uint64_t *bytes,uint64_t *device,uint64_t *inode)
{
 struct stat st;off_t size;(void)user;
 if(fstat(fd,&st))return -errno;
 size=lseek(fd,0,SEEK_END);if(size<=0)return -EINVAL;if(lseek(fd,0,SEEK_SET)!=0)return -EIO;
 *bytes=(uint64_t)size;*device=(uint64_t)st.st_dev;*inode=(uint64_t)st.st_ino;return 0;
}
static int sync_owner(void *user,int fd,uint64_t flags)
{
 struct dma_buf_sync a={flags};(void)user;
 if(flags!=DMA_BUF_SYNC_WRITE && flags!=(DMA_BUF_SYNC_WRITE|DMA_BUF_SYNC_END))return -EINVAL;
 return ioctl(fd,DMA_BUF_IOCTL_SYNC,&a)<0?-errno:0;
}
static void barrier(void *user)
{
 (void)user;
 /* Exporter is DMA/WC; synchronization ioctl may have no begin/end hooks.
  * Order actual owner-map CPU loads/stores, with full system scope on ARM. */
#if defined(__aarch64__)
 __asm__ __volatile__("dmb sy" ::: "memory");
#else
 atomic_thread_fence(memory_order_seq_cst);
#endif
}
const struct lm_owner_ops *lm_linux_owner(void)
{
 static const struct lm_owner_ops ops={NULL,open_owner,request_owner,map_owner,unmap_owner,close_owner,extent,sync_owner,barrier};return &ops;
}
