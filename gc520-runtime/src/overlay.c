/* SPDX-License-Identifier: MIT */
#include "overlay.h"
#include "engine.h"
#include "stage.h"
#include <errno.h>
#include <limits.h>
#include <string.h>

/* Static overlays are transformed once at admission to the render file. No
 * decoded frame or scanout target is ever mapped/read/copied by this module.
 * Same 270-degree physical orientation as the qualified video CSC packet. */
int gp_overlay_rotate(void *output,size_t bytes,const void *input,uint32_t width,uint32_t height)
{
 uint8_t *dst=output;const uint8_t *src=input;
 if(!dst || !src || width!=1080u || (height!=1920u && height!=84u) || bytes!=(size_t)width*height*4u)return -EINVAL;
 for(uint32_t y=0;y<height;++y)for(uint32_t x=0;x<width;++x){
  const uint8_t *pixel=src+((size_t)y*width+x)*4u;
  if(pixel[0]>pixel[3] || pixel[1]>pixel[3] || pixel[2]>pixel[3])return -EINVAL;
  memcpy(dst+((size_t)(width-1u-x)*height+y)*4u,pixel,4);
 }
 return 0;
}
static int call(struct lp_context *g,unsigned long op,void *arg)
{return g->ops.request(g->ops.user,g->fd,op,arg);}
static int upload(struct gp_layer *layer,struct lp_context *g,const void *raw,unsigned planes,uint32_t height)
{
 struct drm_etnaviv_gem_new alloc={0};struct drm_etnaviv_gem_info info={0};
 struct drm_etnaviv_gem_cpu_prep prep={0};struct drm_etnaviv_gem_cpu_fini fini={0};
 uint64_t now;int e;
 size_t plane=(size_t)1080u*height*4u;
 layer->bytes=(uint64_t)plane*planes;
 alloc.size=(layer->bytes+4095u)&~4095ull;alloc.flags=ETNA_BO_WC;
 e=call(g,DRM_IOCTL_ETNAVIV_GEM_NEW,&alloc);
 layer->handle=alloc.handle;
 if(e)return e;
 if(!layer->handle || alloc.flags!=ETNA_BO_WC || alloc.size!=((layer->bytes+4095u)&~4095ull))return -EPROTO;
 info.handle=layer->handle;e=call(g,DRM_IOCTL_ETNAVIV_GEM_INFO,&info);if(e)return e;
 if(info.pad || info.offset%4096u || info.offset>(uint64_t)INT64_MAX-alloc.size)return -EPROTO;
 if(!g->ops.map)return -ENOTSUP;
 e=g->ops.map(g->ops.user,g->fd,info.offset,(size_t)alloc.size,&layer->map);if(e)return e;
 if(!layer->map)return -EFAULT;
 e=g->ops.now_ns(g->ops.user,&now);if(e)return e;
 if(!now || now>(uint64_t)INT64_MAX-500000000u)return -EOVERFLOW;
 now+=500000000u;prep.handle=layer->handle;prep.op=ETNA_PREP_WRITE;
 prep.timeout.tv_sec=(int64_t)(now/1000000000u);prep.timeout.tv_nsec=(int64_t)(now%1000000000u);
 e=call(g,DRM_IOCTL_ETNAVIV_GEM_CPU_PREP,&prep);if(e)return e;layer->cpu_prepared=1;
 memset(layer->map,0,(size_t)alloc.size);
 for(unsigned i=0;i<planes;++i){e=gp_overlay_rotate((uint8_t *)layer->map+plane*i,plane,(const uint8_t *)raw+plane*i,1080,height);if(e)return e;}
 fini.handle=layer->handle;e=call(g,DRM_IOCTL_ETNAVIV_GEM_CPU_FINI,&fini);if(e)return e;
 layer->cpu_prepared=0;
 e=g->ops.unmap(g->ops.user,layer->map,(size_t)alloc.size);if(e)return e;
 layer->map=NULL;return 0;
}
int gp_overlay_prepare(struct gp_layers *layers,struct lp_context *g,const void *app,size_t app_bytes,const void *atlas,size_t atlas_bytes)
{
 int e;
 if(!layers || !g || layers->attempted || !atlas || atlas_bytes!=GP_STAGE_ATLAS_BYTES ||
    (!app && app_bytes) || (app && app_bytes!=GP_STAGE_APP_BYTES) || !g->ops.map || !g->ops.unmap)return -EINVAL;
 layers->attempted=1;
 /* None is strictly transparent. App pixels cannot write into the platform
  * band's logical footprint, even if an earlier admission layer is faulty. */
 for(size_t i=0;i<GP_STAGE_PLANE_BYTES;++i)if(((const uint8_t *)atlas)[i])return -EINVAL;
 if(app)for(size_t i=(size_t)1080u*1836u*4u;i<GP_STAGE_APP_BYTES;++i)if(((const uint8_t *)app)[i])return -EINVAL;
 e=upload(&layers->atlas,g,atlas,3,84);if(e)return e;
 if(app){e=upload(&layers->app,g,app,1,1920);if(e)return e;}
 if(layers->app.handle && layers->app.handle==layers->atlas.handle){layers->app.handle=0;return -EPROTO;}
 layers->ready=1;return 0;
}
static void state(struct le2d_record *r,uint32_t reg,uint32_t value)
{r->words[r->word_count++]=0x08010000u|(reg>>2);r->words[r->word_count++]=value;}
int gp_overlay_packet(uint32_t target,uint32_t source,int atlas,unsigned glyph,struct lt_packet *p)
{
 static const uint32_t reset[]={0x1208,0x1218,0x121c,0x1220,0x1224,0x126c,0x1278,0x127c,0x1280,0x12b4,0x12b8,0x12bc,0x12c4,0x12c8,0x12cc,0x12d0,0x12d4,0x12d8};
 struct le2d_record *r;uint32_t width=atlas?84u:1920u,x=atlas?1836u:0u;
 uint32_t offset=atlas?glyph*GP_STAGE_PLANE_BYTES:0u;
 if(!p || !target || !source || target==source || (atlas!=0 && atlas!=1) || glyph>2u || (!atlas && glyph))return -EINVAL;
 memset(p,0,sizeof(*p));r=&p->record;r->abi=1;r->frame_id=1;r->scene_generation=1;
 /* Source-backed PictOpOver ONE/INVERSED premultiplied PE20 tuple from the
  * existing alpha recorder. Fixed unscaled physical coordinates, no new ROP,
  * alpha substitution, quantization fix, feature override or qualification. */
 state(r,0x380c,8);
 for(size_t i=0;i<sizeof(reset)/sizeof(reset[0]);++i)state(r,reset[i],0);
 state(r,0x1204,width*4u);state(r,0x120c,6u<<24);state(r,0x1210,0);state(r,0x1214,width|(1080u<<16));
 p->relocs[0]=(struct drm_etnaviv_gem_submit_reloc){r->word_count*4u+4u,0,offset,0};
 state(r,0x1200,0);
 p->relocs[1]=(struct drm_etnaviv_gem_submit_reloc){r->word_count*4u+4u,1,64,0};
 state(r,0x1228,0);
 state(r,0x122c,7680);state(r,0x1230,0);state(r,0x1234,0x2006);state(r,0x125c,0x0030ccccu);
 state(r,0x1260,x);state(r,0x1264,1920u|(1080u<<16));state(r,0x1268,255);
 state(r,0x1270,0);state(r,0x1274,0);state(r,0x12c0,0);state(r,0x12e8,0xffffffffu);state(r,0x12ec,0xffffffffu);
 state(r,0x127c,1);state(r,0x1280,0x31000000u);
 r->words[r->word_count++]=0x20000100u;r->words[r->word_count++]=0;
 r->words[r->word_count++]=x;r->words[r->word_count++]=1920u|(1080u<<16);state(r,0x380c,8);
 p->nr_bos=2;p->nr_relocs=2;
 p->bos[0]=(struct drm_etnaviv_gem_submit_bo){.handle=source,.flags=ETNA_SUBMIT_BO_READ};
 p->bos[1]=(struct drm_etnaviv_gem_submit_bo){.handle=target,.flags=ETNA_SUBMIT_BO_READ|ETNA_SUBMIT_BO_WRITE};
 return 0;
}
int gp_overlay_cleanup(struct gp_layers *layers,struct lp_context *g)
{
 struct gp_layer *all[]={&layers->app,&layers->atlas};int error=0,e;
 for(unsigned i=0;i<2;++i){struct gp_layer *p=all[i];
  if(p->cpu_prepared){struct drm_etnaviv_gem_cpu_fini fini={p->handle,0};e=call(g,DRM_IOCTL_ETNAVIV_GEM_CPU_FINI,&fini);if(e && !error)error=e;p->cpu_prepared=0;}
  if(p->map){e=g->ops.unmap(g->ops.user,p->map,(size_t)((p->bytes+4095u)&~4095ull));if(e && !error)error=e;p->map=NULL;}
  if(p->handle){struct drm_gem_close close={p->handle,0};p->handle=0;e=call(g,DRM_IOCTL_GEM_CLOSE,&close);if(e && !error)error=e;}
 }
 return error;
}
int gp_overlay_append(struct lt_packet *base,uint32_t target,uint32_t source,int atlas,unsigned glyph)
{
 struct lt_packet extra;uint32_t indices[2],words,relocs;int e;
 if(!base || base->nr_bos>LT_MAX_BOS || base->nr_relocs>LE2D_MAX_RELOCS || base->record.word_count>LE2D_MAX_WORDS)return -EINVAL;
 e=gp_overlay_packet(target,source,atlas,glyph,&extra);if(e)return e;
 words=base->record.word_count;relocs=base->nr_relocs;
 if(extra.record.word_count>LE2D_MAX_WORDS-words || extra.nr_relocs>LE2D_MAX_RELOCS-relocs)return -EOVERFLOW;
 /* Merge identities, not raw BO indices, preserving target READ|WRITE. */
 for(uint32_t i=0;i<2;++i){uint32_t j;
  for(j=0;j<base->nr_bos;++j)if(base->bos[j].handle==extra.bos[i].handle)break;
  if(j==base->nr_bos){if(j==LT_MAX_BOS)return -EOVERFLOW;base->bos[j]=extra.bos[i];++base->nr_bos;}
  else base->bos[j].flags|=extra.bos[i].flags;
  indices[i]=j;
 }
 memcpy(base->record.words+words,extra.record.words,(size_t)extra.record.word_count*4u);
 for(uint32_t i=0;i<extra.nr_relocs;++i){struct drm_etnaviv_gem_submit_reloc r=extra.relocs[i];r.submit_offset+=words*4u;r.reloc_idx=indices[r.reloc_idx];base->relocs[relocs+i]=r;}
 base->record.word_count+=extra.record.word_count;base->nr_relocs+=extra.nr_relocs;
 return 0;
}
