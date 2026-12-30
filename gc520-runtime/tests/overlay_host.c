/* SPDX-License-Identifier: MIT */
#include "engine.h"
#include "stage.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned checks;
#define CHECK(c) do{++checks;if(!(c)){fprintf(stderr,"overlay test line %d\n",__LINE__);exit(2);}}while(0)
struct allocation {uint8_t *bytes;size_t size;unsigned live,mapped,prepared;};
struct fake {struct allocation bo[2];unsigned count,calls,at,hit,closed,maps,unmaps,preps,finis;};
static int step(struct fake *f){++f->calls;if(f->calls==f->at){++f->hit;return -EIO;}return 0;}
static struct allocation *bo(struct fake *f,uint32_t handle)
{CHECK(handle>=10u && handle<12u);return &f->bo[handle-10u];}
static int request_layer(void *u,int fd,unsigned long op,void *arg)
{
 struct fake *f=u;CHECK(fd==7);if(step(f))return -EIO;
 if(op==DRM_IOCTL_ETNAVIV_GEM_NEW){struct drm_etnaviv_gem_new *n=arg;CHECK(n->flags==ETNA_BO_WC && n->size%4096u==0 && f->count<2u);n->handle=10u+f->count;f->bo[f->count++]=(struct allocation){.size=(size_t)n->size,.live=1};return 0;}
 if(op==DRM_IOCTL_ETNAVIV_GEM_INFO){struct drm_etnaviv_gem_info *i=arg;CHECK(bo(f,i->handle)->live);i->offset=(uint64_t)i->handle*4096u;return 0;}
 if(op==DRM_IOCTL_ETNAVIV_GEM_CPU_PREP){struct drm_etnaviv_gem_cpu_prep *p=arg;struct allocation *a=bo(f,p->handle);CHECK(a->live && a->mapped && !a->prepared && p->op==ETNA_PREP_WRITE && p->timeout.tv_sec==1 && p->timeout.tv_nsec==500000000);a->prepared=1;++f->preps;return 0;}
 if(op==DRM_IOCTL_ETNAVIV_GEM_CPU_FINI){struct drm_etnaviv_gem_cpu_fini *p=arg;struct allocation *a=bo(f,p->handle);CHECK(a->live && a->mapped && a->prepared && !p->flags);a->prepared=0;++f->finis;return 0;}
 if(op==DRM_IOCTL_GEM_CLOSE){struct drm_gem_close *p=arg;struct allocation *a=bo(f,p->handle);CHECK(a->live && !a->mapped && !a->prepared);free(a->bytes);a->bytes=NULL;a->live=0;++f->closed;return 0;}
 CHECK(0);return -EINVAL;
}
static int map_layer(void *u,int fd,uint64_t offset,size_t bytes,void **out)
{struct fake *f=u;struct allocation *a;CHECK(fd==7 && offset%4096u==0);if(step(f))return -EIO;a=bo(f,(uint32_t)(offset/4096u));CHECK(a->live && !a->mapped && a->size==bytes);a->bytes=malloc(bytes);CHECK(a->bytes);a->mapped=1;*out=a->bytes;++f->maps;return 0;}
static int unmap_layer(void *u,void *p,size_t bytes)
{struct fake *f=u;if(step(f))return -EIO;for(unsigned i=0;i<f->count;++i)if(f->bo[i].bytes==p){CHECK(f->bo[i].mapped && !f->bo[i].prepared && f->bo[i].size==bytes);f->bo[i].mapped=0;++f->unmaps;return 0;}CHECK(0);return -EINVAL;}
static int time_layer(void *u,uint64_t *out)
{struct fake *f=u;if(step(f))return -EIO;*out=1000000000u;return 0;}
static void context(struct lp_context *g,struct fake *f)
{memset(g,0,sizeof(*g));g->fd=7;g->ops=(struct lt_ops){.user=f,.request=request_layer,.map=map_layer,.unmap=unmap_layer,.now_ns=time_layer};}
static uint32_t value(const struct lt_packet *p,uint32_t reg)
{uint32_t found=0;for(uint32_t i=0;i+1u<p->record.word_count;i+=2u)if(p->record.words[i]==(0x08010000u|(reg>>2)))found=p->record.words[i+1u];return found;}
int main(void)
{
 uint8_t *app=calloc(1,GP_STAGE_APP_BYTES),*atlas=calloc(1,GP_STAGE_ATLAS_BYTES);struct gp_layers layers;struct lp_context g;struct fake f;struct lt_packet packet;unsigned calls;
 CHECK(app && atlas);
 /* Inverse sampling follows the qualified CSC packet's rotation, independent
  * of the static uploader's forward coordinate formula. Literal corners pin
  * the physical panel orientation as a second oracle. */
 {struct le2d_frame frame;uint8_t *rotated=malloc(GP_STAGE_APP_BYTES);lp_frame(&frame);
  CHECK(rotated && frame.ops[0].rotation==270 && frame.ops[0].source.width==1080 && frame.ops[0].source.height==1920);
  for(unsigned y=0;y<1920;++y)for(unsigned x=0;x<1080;++x){size_t at=((size_t)y*1080u+x)*4u;app[at]=(uint8_t)(x%251u);app[at+1u]=(uint8_t)(y%253u);app[at+2u]=(uint8_t)((x+y)%255u);app[at+3u]=255;}
  CHECK(!gp_overlay_rotate(rotated,GP_STAGE_APP_BYTES,app,1080,1920));
  for(unsigned dy=0;dy<frame.target.height;++dy)for(unsigned dx=0;dx<frame.target.width;++dx){unsigned sx,sy;
   switch(frame.ops[0].rotation){case 270:sx=frame.ops[0].source.width-1u-dy;sy=dx;break;case 90:sx=dy;sy=frame.ops[0].source.height-1u-dx;break;default:abort();}
   if(memcmp(rotated+((size_t)dy*frame.target.width+dx)*4u,app+((size_t)sy*frame.ops[0].source.width+sx)*4u,4))CHECK(0);
  }CHECK(1);
  const unsigned corners[][4]={{0,0,0,1079},{1079,0,0,0},{0,1919,1919,1079},{1079,1919,1919,0}};
  for(unsigned i=0;i<4;++i)CHECK(!memcmp(app+((size_t)corners[i][1]*1080u+corners[i][0])*4u,rotated+((size_t)corners[i][3]*1920u+corners[i][2])*4u,4));
  free(rotated);memset(app,0,GP_STAGE_APP_BYTES);
 }

 /* Asymmetric corner markers establish the exact 270-degree mapping. */
 const uint8_t red[]={0,0,128,128},blue[]={255,0,0,255},green[]={0,255,0,255};
 memcpy(app,red,4);memcpy(app+1079u*4u,blue,4);memcpy(atlas+GP_STAGE_PLANE_BYTES+((size_t)83u*1080u+1079u)*4u,green,4);
 memset(&layers,0,sizeof(layers));memset(&f,0,sizeof(f));context(&g,&f);
 CHECK(!gp_overlay_prepare(&layers,&g,app,GP_STAGE_APP_BYTES,atlas,GP_STAGE_ATLAS_BYTES));calls=f.calls;
 CHECK(layers.ready && layers.atlas.handle==10 && layers.app.handle==11 && f.preps==2 && f.finis==2 && f.maps==2 && f.unmaps==2);
 CHECK(!memcmp(f.bo[1].bytes+(size_t)1079u*1920u*4u,red,4));CHECK(!memcmp(f.bo[1].bytes,blue,4));
 CHECK(!memcmp(f.bo[0].bytes+GP_STAGE_PLANE_BYTES+83u*4u,green,4));
 CHECK(!gp_overlay_packet(20,11,0,0,&packet));CHECK(packet.nr_bos==2 && packet.nr_relocs==2 && packet.bos[0].flags==ETNA_SUBMIT_BO_READ && packet.bos[1].flags==(ETNA_SUBMIT_BO_READ|ETNA_SUBMIT_BO_WRITE));
 CHECK(value(&packet,0x127c)==1 && value(&packet,0x1280)==0x31000000u && value(&packet,0x1204)==7680 && value(&packet,0x1260)==0 && packet.relocs[0].reloc_offset==0 && packet.relocs[1].reloc_offset==64);
 CHECK(!gp_overlay_packet(20,10,1,2,&packet));CHECK(value(&packet,0x1204)==336 && value(&packet,0x1260)==1836 && packet.relocs[0].reloc_offset==2u*GP_STAGE_PLANE_BYTES);
 CHECK(gp_overlay_packet(20,20,1,1,&packet)==-EINVAL && gp_overlay_packet(20,10,1,3,&packet)==-EINVAL);
 CHECK(!gp_overlay_cleanup(&layers,&g) && f.closed==2);
 for(unsigned at=1;at<=calls;++at){memset(&layers,0,sizeof(layers));memset(&f,0,sizeof(f));f.at=at;context(&g,&f);CHECK(gp_overlay_prepare(&layers,&g,app,GP_STAGE_APP_BYTES,atlas,GP_STAGE_ATLAS_BYTES)!=0 && f.hit);f.at=0;CHECK(!gp_overlay_cleanup(&layers,&g));CHECK(f.closed==f.count);}
 memset(&layers,0,sizeof(layers));memset(&f,0,sizeof(f));context(&g,&f);app[(size_t)1080u*1836u*4u]=1;CHECK(gp_overlay_prepare(&layers,&g,app,GP_STAGE_APP_BYTES,atlas,GP_STAGE_ATLAS_BYTES)==-EINVAL && !f.calls);app[(size_t)1080u*1836u*4u]=0;
 memset(&layers,0,sizeof(layers));atlas[0]=1;CHECK(gp_overlay_prepare(&layers,&g,NULL,0,atlas,GP_STAGE_ATLAS_BYTES)==-EINVAL && !f.calls);atlas[0]=0;
 memset(&layers,0,sizeof(layers));app[0]=255;CHECK(gp_overlay_prepare(&layers,&g,app,GP_STAGE_APP_BYTES,atlas,GP_STAGE_ATLAS_BYTES)==-EINVAL);CHECK(!gp_overlay_cleanup(&layers,&g));
 free(app);free(atlas);printf("{\"pass\":true,\"assertions\":%u,\"device_execution\":false,\"video_or_target_maps\":0}\n",checks);return 0;
}
