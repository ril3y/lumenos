/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "../qualified/native-decoded/native.h"
#include "linux/dma-buf.h"
#include "linux/sync_file.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../test-package/tools/gc520/transport/csc-panel/golden.h"
static unsigned checks;
#define CHECK(x) do{++checks;if(!(x)){fprintf(stderr,"FAIL line%d %s\n",__LINE__,#x);return 1;}}while(0)
struct fake {
 unsigned calls,fail_at,hit,bad,submits,allocs,maps,owner_allocs,owner_maps,exports,imports,reads,writes,finis;
 unsigned closes,owner_closes,unmaps,owner_unmaps,destroys,write_start,write_end,read_start,read_end,barriers,snapshots,releases;
 int render_live,owner_live,export_live,owner_bo,source_live,source_import,target_import,fence_live,epoch,owner_epoch,completed;
 int customer,feature,owner_name,cap,bad_logical,bad_extent,bad_pitch,invalid_fence,status,corrupt,overflow,partial,bad_source;
 uint64_t now;uint8_t *data[2];struct lx_context *context;
};
static int event(struct fake *f){++f->calls;if(f->calls==f->fail_at){f->hit=1;return -EIO;}return 0;}
static int bad(struct fake *f){++f->bad;return -EPROTO;}
static int open_render(void *u,const char *name){struct fake *f=u;if(event(f))return -EIO;
 if(strcmp(name,"etnaviv") || f->render_live)return bad(f);


 f->render_live=1;return 7;}
static int close_render(void *u,int fd){struct fake *f=u;if(event(f))return -EIO;
 if(fd==9 && f->fence_live && f->completed){f->fence_live=0;++f->closes;return 0;}
 if(fd==7 && f->render_live){f->render_live=f->source_import=f->target_import=0;++f->closes;return 0;}return bad(f);

 }
static int request(void *u,int fd,unsigned long op,void *arg)
{
 static const uint32_t words[]={0xe02c7eca,0xe9399eff,0xfe1fb2db,0xceff0080,0x10000005,0,0x20000,0,0,0,0,0,0};struct fake *f=u;
 if(event(f))return -EIO;
 if(op==SYNC_IOC_FILE_INFO){struct sync_file_info *a=arg;if(fd!=9 || !f->fence_live)return bad(f);

 a->status=f->status;f->completed=a->status==1;return 0;}
 if(fd!=7 || !f->render_live)return bad(f);


 if(op==DRM_IOCTL_VERSION){struct drm_version *a=arg;memcpy(a->name,"etnaviv",7);a->name_len=7;return 0;}
 if(op==DRM_IOCTL_ETNAVIV_GET_PARAM){struct drm_etnaviv_param *a=arg;
  if(a->param==ETNAVIV_PARAM_GPU_MODEL){if(a->pipe==0){a->value=0x600;return 0;}if(a->pipe==2){a->value=0x520;return 0;}return -ENXIO;}
  if(a->pipe!=2)return bad(f);


  if(a->param==ETNAVIV_PARAM_GPU_REVISION)a->value=0x5341;
  else if(a->param==ETNAVIV_PARAM_GPU_PRODUCT_ID)a->value=0x5202;
  else if(a->param==ETNAVIV_PARAM_GPU_CUSTOMER_ID)a->value=f->customer?0x204u:0u;
  else if(a->param==ETNAVIV_PARAM_GPU_ECO_ID)a->value=0;
  else if(a->param>=ETNAVIV_PARAM_GPU_FEATURES_0 && a->param<ETNAVIV_PARAM_GPU_FEATURES_0+13u){unsigned i=a->param-ETNAVIV_PARAM_GPU_FEATURES_0;a->value=words[i];if(f->feature==(int)i+1)a->value^=1;}
  else return bad(f);

 return 0;}
 if(op==DRM_IOCTL_PRIME_FD_TO_HANDLE){struct drm_prime_handle *a=arg;
  if(a->flags || a->handle)return bad(f);

  if(a->fd==40 && f->export_live && f->owner_bo && !f->target_import && f->write_end){a->handle=11;f->target_import=1;++f->imports;return 0;}
  if(a->fd==50 && f->source_live && !f->source_import && f->snapshots==1){a->handle=12;f->source_import=1;++f->imports;return 0;}
  return bad(f);
 }
 if(op==DRM_IOCTL_ETNAVIV_GEM_SUBMIT){struct drm_etnaviv_gem_submit *a=arg;
  const struct drm_etnaviv_gem_submit_bo *b=(void *)(uintptr_t)a->bos;
  const struct drm_etnaviv_gem_submit_reloc *rel=(void *)(uintptr_t)a->relocs;
  if(f->submits || !f->source_live || !f->source_import || !f->target_import || !f->owner_bo || !f->owner_maps || f->owner_epoch ||
   a->pipe!=2 || a->exec_state!=ETNA_PIPE_2D || a->nr_bos!=2 || a->nr_relocs!=3 || a->flags!=ETNA_SUBMIT_FENCE_FD_OUT || a->fence_fd!=-1 ||
   a->fence || a->pmrs || a->nr_pmrs || a->stream_size!=sizeof(golden) || memcmp((void *)(uintptr_t)a->stream,golden,sizeof(golden)) ||
   b[0].handle!=12 || b[0].flags!=1 || b[0].presumed || b[1].handle!=11 || b[1].flags!=3 || b[1].presumed ||
   rel[0].submit_offset!=188 || rel[0].reloc_offset || rel[0].reloc_idx || rel[0].flags ||
   rel[1].submit_offset!=196 || rel[1].reloc_offset!=64 || rel[1].reloc_idx!=1 || rel[1].flags ||
   rel[2].submit_offset!=204 || rel[2].reloc_offset!=2088960 || rel[2].reloc_idx || rel[2].flags)return bad(f);

  ++f->submits;memcpy(f->data[0],f->context->expected,LM_TARGET_BYTES); /* policy fake, not arithmetic proof */
  if(f->corrupt==1)f->data[0][64]^=1;
  if(f->corrupt==2)f->data[0][LM_TARGET_BYTES-1u]^=1;
  if(f->invalid_fence==1)a->fence_fd=-1;
  else if(f->invalid_fence==2)a->fence_fd=7;
  else if(f->invalid_fence==3)a->fence_fd=13;
  else if(f->invalid_fence==4)a->fence_fd=40;
  else if(f->invalid_fence==5)a->fence_fd=50;
  else {a->fence_fd=9;f->fence_live=1;}return 0;}
 if(op==DRM_IOCTL_GEM_CLOSE){struct drm_gem_close *a=arg;
  if(a->handle==11 && f->target_import){f->target_import=0;return 0;}
  if(a->handle==12 && f->source_import){f->source_import=0;return 0;}return bad(f);
 }
 return bad(f);
  /* GEM_NEW/INFO/PREP/FINI and display ioctls are forbidden. */
}
static int map_render(void *u,int fd,uint64_t off,size_t bytes,void **out)
{struct fake *f=u;(void)fd;(void)off;(void)bytes;(void)out;return bad(f);
 }
static int unmap_render(void *u,void *map,size_t bytes)
{struct fake *f=u;(void)map;(void)bytes;return bad(f);
 }
static int now(void *u,uint64_t *value){struct fake *f=u;if(event(f))return -EIO;f->now+=1000000;*value=f->overflow?UINT64_MAX-1u:f->now;return 0;}
static int wait_fd(void *u,int fd,uint64_t deadline){struct fake *f=u;if(event(f))return -EIO;
 if(fd!=9 || !f->fence_live || deadline<=f->now)return bad(f);

 return 0;}
static int open_owner(void *u,const char *path){struct fake *f=u;if(event(f))return -EIO;
 if(strcmp(path,"/dev/dri/by-path/platform-32e00000.lcdif-card") || f->owner_live)return bad(f);

 f->owner_live=1;return 13;}
static int request_owner(void *u,int fd,unsigned long op,void *arg){struct fake *f=u;if(event(f))return -EIO;
 if(fd!=13 || !f->owner_live)return bad(f);


 if(op==DRM_IOCTL_VERSION){struct drm_version *a=arg;memcpy(a->name,f->owner_name?"etnaviv__":"mxsfb-drm",9);a->name_len=9;return 0;}
 if(op==DRM_IOCTL_GET_CAP){struct drm_get_cap *a=arg;if(a->capability!=DRM_CAP_DUMB_BUFFER)return bad(f);

 a->value=f->cap?0u:1u;return 0;}
 if(op==DRM_IOCTL_MODE_CREATE_DUMB){struct drm_mode_create_dumb *a=arg;
  if(a->width!=1920 || a->height!=1081 || a->bpp!=32 || a->handle || a->pitch || a->size || a->flags || f->owner_allocs)return bad(f);


  ++f->owner_allocs;f->owner_bo=1;a->handle=77;a->pitch=f->bad_pitch?7744u:7680u;a->size=f->bad_logical?LM_TARGET_BYTES:LM_LOGICAL_BYTES;return 0;}
 if(op==DRM_IOCTL_PRIME_HANDLE_TO_FD){struct drm_prime_handle *a=arg;
  if(a->handle!=77 || a->flags!=(DRM_CLOEXEC|DRM_RDWR) || a->fd!=-1 || !f->owner_bo || f->export_live)return bad(f);


  ++f->exports;f->export_live=1;a->fd=40;return 0;}
 if(op==DRM_IOCTL_MODE_MAP_DUMB){struct drm_mode_map_dumb *a=arg;
  if(a->handle!=77 || !f->owner_bo || a->pad)return bad(f);

 a->offset=8192;return 0;}
 if(op==DRM_IOCTL_MODE_DESTROY_DUMB){struct drm_mode_destroy_dumb *a=arg;
  if(a->handle!=77 || !f->owner_bo || f->target_import || f->export_live || (f->submits && !f->completed))return bad(f);


  f->owner_bo=0;++f->destroys;return 0;}
 return bad(f);

  /* ANY display/master/FB ioctl is a mock failure. */
}
static int map_owner(void *u,int fd,uint64_t offset,size_t bytes,void **out){struct fake *f=u;if(event(f))return -EIO;
 if(fd!=13 || offset!=8192 || bytes!=LM_TARGET_BYTES || !f->owner_bo || f->owner_maps)return bad(f);


 ++f->owner_maps;*out=f->data[0];return 0;}
static int unmap_owner(void *u,void *map,size_t bytes){struct fake *f=u;if(event(f))return -EIO;
 if(map!=f->data[0] || bytes!=LM_TARGET_BYTES || f->owner_unmaps || (f->submits && !f->completed))return bad(f);


 ++f->owner_unmaps;return 0;}
static int close_owner(void *u,int fd){struct fake *f=u;if(event(f))return -EIO;
 if(f->submits && !f->completed)return bad(f);


 if(fd==40 && f->export_live){f->export_live=0;++f->owner_closes;return 0;}
 if(fd==13 && f->owner_live){f->owner_live=f->owner_bo=0;++f->owner_closes;return 0;}return bad(f);

 }
static int extent(void *u,int fd,uint64_t *bytes,uint64_t *device,uint64_t *inode){struct fake *f=u;if(event(f))return -EIO;
 if(fd!=40 || !f->export_live)return bad(f);

 *bytes=f->bad_extent?LM_LOGICAL_BYTES:LM_TARGET_BYTES;*device=10;*inode=201;return 0;}
static int sync_owner(void *u,int fd,uint64_t flags){struct fake *f=u;
 if(flags&DMA_BUF_SYNC_END){if(!f->owner_epoch)return bad(f);

 f->owner_epoch=0;}
 if(event(f))return -EIO;
 if(fd!=40 || !f->export_live)return bad(f);


 if(flags==DMA_BUF_SYNC_WRITE){if(f->submits || f->owner_epoch)return bad(f);

 f->owner_epoch=1;++f->write_start;return 0;}
 if(flags==(DMA_BUF_SYNC_WRITE|DMA_BUF_SYNC_END)){++f->write_end;return 0;}
 if(flags==DMA_BUF_SYNC_READ){if(!f->completed || f->owner_epoch)return bad(f);

 f->owner_epoch=1;++f->read_start;return 0;}
 if(flags==(DMA_BUF_SYNC_READ|DMA_BUF_SYNC_END)){++f->read_end;return 0;}return bad(f);

 }
static void barrier(void *u){struct fake *f=u;++f->barriers;if(!f->owner_epoch)++f->bad;}
static int acquire(void *u,struct ld_source *s)
{
 struct fake *f=u;if(event(f))return -EIO;
 if(f->source_live)return bad(f);

 f->source_live=1;
 *s=(struct ld_source){.generation=1,.fd_bytes=3657728,.memory_bytes=3655712,.offset={0,2088960},.storage_device=11,.storage_inode=300,
 .fourcc=LD_NV12,.width=1080,.height=1920,.pitch={1088,1088},.plane_count=2,.memory_count=1,.crop_width=1080,.crop_height=1920,.fd=50,
 .dmabuf=1,.producer_complete=1,.lease_held=1,.explicit_colorimetry=1,.bt601_limited=1,.progressive=1,.square_pixels=1,.linear_caps=1};
 if(f->bad_source)s->bt601_limited=0;
 return f->partial?-EIO:0;
}
static int release(void *u)
{
 struct fake *f=u;if(event(f))return -EIO;
 if(f->source_import || f->target_import || f->fence_live)return bad(f);

 ++f->releases;f->source_live=0;return 0;
}
