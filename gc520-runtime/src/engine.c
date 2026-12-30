/* SPDX-License-Identifier: MIT */
#include "engine.h"
#include "drm_nodes.h"
#include "linux/dma-buf.h"
#include "linux/sync_file.h"
#include <errno.h>
#include <limits.h>
#include <string.h>
static int request(struct lp_context *c,unsigned long op,void *arg)
{return c->ops.request(c->ops.user,c->fd,op,arg);
 }
static int param(struct lp_context *c,uint32_t core,uint32_t p,uint64_t *v)
{struct drm_etnaviv_param a={core,p,0};
 int e=request(c,DRM_IOCTL_ETNAVIV_GET_PARAM,&a);
 if(!e)*v=a.value;
 return e;
 }
static int identify(struct lp_context *c,struct ld_result *r)
{
    /* This observed profile is distinct from the conditional customer0x204 hwdb
     * entry. No flags are forced, and no operation is thereby qualified. */
    static const uint32_t observed_features[13]={0xe02c7ecau, 0xe9399effu, 0xfe1fb2dbu, 0xceff0080u, 0x10000005u, 0x00000000u, 0x00020000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u};
    char name[32]={0};
 struct drm_version v={0};
 uint32_t i,found=0;
    v.name=name;
 v.name_len=sizeof(name);
    if(request(c,DRM_IOCTL_VERSION,&v))return -ENODEV;
    if(v.name_len!=7 || memcmp(name,"etnaviv",7))return -ENODEV;
    for(i=0;i<ETNA_MAX_PIPES;++i){
        uint64_t m;
  int e=param(c,i,ETNAVIV_PARAM_GPU_MODEL,&m);
        if(e==-ENXIO)continue;
        if(e)return e;
        if(m==0x520u){++found;
   r->core=i;
   r->model=m;
   }
    }
    if(found!=1)return -ENODEV;
    if(param(c,r->core,ETNAVIV_PARAM_GPU_REVISION,&r->revision) ||
       param(c,r->core,ETNAVIV_PARAM_GPU_PRODUCT_ID,&r->product) ||
       param(c,r->core,ETNAVIV_PARAM_GPU_CUSTOMER_ID,&r->customer) ||
       param(c,r->core,ETNAVIV_PARAM_GPU_ECO_ID,&r->eco))return -ENODEV;
    if(r->revision!=0x5341u || r->product!=0x5202u || r->customer!=0u || r->eco)return -ENODEV;
    for(i=0;i<13;++i){uint64_t x;
        if(param(c,r->core,ETNAVIV_PARAM_GPU_FEATURES_0+i,&x) || x>UINT32_MAX)return -ENODEV;
        r->features[i]=(uint32_t)x;
        if(r->features[i]!=observed_features[i])return -ENODEV;
    }
    if(!(r->features[0]&LT_FEATURE_2D) || !(r->features[1]&LT_FEATURE_PE20) ||
        (r->features[0]&(0x4u|0x04000000u)))return -ENODEV;
    return 0;
}
static int failure(struct gp_context *c,int error)
{c->failed=1;
 if(!c->error)c->error=error;
 return error;
 }
static int tick(struct gp_context *c,struct lp_context *g,uint64_t *out)
{int e=g->ops.now_ns(g->ops.user,out);
 if(e)return e;
 if(!*out || *out<c->last_ns)return -EPROTO;
 c->last_ns=*out;
 return 0;
 }
static int uncertain(struct gp_context *c,struct lp_context *g,int e)
{c->quarantined=1;
 g->state=LT_QUARANTINED;
 return failure(c,e);
 }
void gp_init(struct gp_context *c,const struct lt_ops *gpu,const struct lm_owner_ops owner[GP_SLOTS],const struct lumenos_gc520_producer *producer)
{
 memset(c,0,sizeof(*c));
 for(unsigned i=0;i<GP_SLOTS;++i)lm_init(&c->slots[i].owner,gpu,&owner[i]);
 c->render_fd=-1;
 c->producer=*producer;
 c->source.fd=-1;
}
int gp_setup(struct gp_context *c)
{
 if(!c || c->used || c->cleanup_called)return -EALREADY;
 c->used=1;
 if(!c->producer.pull || !c->producer.release || !c->producer.finish)return failure(c,-EINVAL);
 for(unsigned i=0;i<GP_SLOTS;++i){struct gp_slot *s=&c->slots[i];
  struct lp_context *g=&s->owner.gpu;
  struct drm_prime_handle imported={0};
  int e;
  if(!g->ops.open_render || !g->ops.close_fd || !g->ops.request || !g->ops.now_ns || !g->ops.wait_fd || !g->ops.unmap ||
   !s->owner.owner.open || !s->owner.owner.request || !s->owner.owner.map || !s->owner.owner.unmap || !s->owner.owner.close ||
   !s->owner.owner.extent || !s->owner.owner.sync || !s->owner.owner.barrier)return failure(c,-EINVAL);
  if(!i){g->fd=g->ops.open_render(g->ops.user,GP_ETNAVIV_RENDER);
   if(g->fd<0){e=g->fd;
    g->fd=-1;
    return failure(c,e);
    }
   c->render_fd=g->fd;
   ++c->render_opens;
   e=identify(g,&s->result.identity);
   if(e)return failure(c,e);
  }else {g->fd=c->render_fd;
   s->result.identity=c->slots[0].result.identity;
   }
  g->state=LT_OPEN;
  e=lx_owner_prepare(&s->owner,&s->result);
  if(e)return failure(c,e);
  if(i && s->result.storage_device==c->slots[0].result.storage_device && s->result.storage_inode==c->slots[0].result.storage_inode)return failure(c,-ESTALE);
  imported.fd=s->owner.export_fd;
  e=request(g,DRM_IOCTL_PRIME_FD_TO_HANDLE,&imported);
  if(e)return failure(c,e);
  if(!imported.handle)return failure(c,-EPROTO);
  g->bo[0].handle=imported.handle;
  ++s->result.prime_imports;
  g->state=LT_ALLOCATED;
 }
 {uintptr_t a=(uintptr_t)c->slots[0].owner.owner_map,b=(uintptr_t)c->slots[1].owner.owner_map;
  if(!a || !b || a>UINTPTR_MAX-LM_TARGET_BYTES || b>UINTPTR_MAX-LM_TARGET_BYTES || !(a+LM_TARGET_BYTES<=b || b+LM_TARGET_BYTES<=a))return failure(c,-EINVAL);
  }
 c->setup_complete=1;
 return 0;
}
static int live_fd(const struct gp_context *c,int fd)
{
 for(unsigned i=0;i<GP_SLOTS;++i)if(fd==c->slots[i].owner.gpu.fd || fd==c->slots[i].owner.owner_fd || fd==c->slots[i].owner.export_fd)return 1;
 return 0;
}
int gp_prefetch(struct gp_context *c,uint32_t slot,uint64_t index)
{
 struct gp_slot *s;
 struct lp_context *g;
 struct drm_prime_handle imported={0};
 uint64_t pts=0,generation=0;
 int e;
 if(!c || !c->setup_complete || c->failed || c->cleanup_called || c->pending || c->acquire_attempted ||
   slot>=GP_SLOTS || index==UINT64_MAX || index!=c->next_index || slot!=index%GP_SLOTS)return -EINVAL;
 s=&c->slots[slot];
 g=&s->owner.gpu;
 if(s->phase!=GP_FREE && s->phase!=GP_CONSUMER)return failure(c,-EBUSY);
 if(g->bo[1].handle || g->fence_fd>=0 || g->state!=LT_ALLOCATED)return failure(c,-EBUSY);
 if(c->eos)return LUMENOS_GC520_EOS;
 c->pending=1;
 c->pending_index=index;
 c->pending_slot=slot;
 c->acquire_attempted=1;
 c->source.fd=-1;
 e=c->producer.pull(c->producer.user,index,&c->source,&pts,&generation);
 if(e==-EAGAIN || e==LUMENOS_GC520_EOS){
  if(c->source.fd!=-1)return failure(c,-EPROTO);
  c->pending=0;
  c->acquire_attempted=0;
  if(e==LUMENOS_GC520_EOS)c->eos=1;
  return e;
 }
 if(e)return failure(c,e);
 if(generation!=index+1u || (index && pts<=c->last_pts))return failure(c,-ESTALE);
 c->last_pts=pts;
 e=ld_validate(&c->source);
 if(e)return failure(c,e);
 if(live_fd(c,c->source.fd))return failure(c,-EPROTO);
 for(unsigned j=0;j<GP_SLOTS;++j)if(c->source.storage_device==c->slots[j].result.storage_device && c->source.storage_inode==c->slots[j].result.storage_inode)return failure(c,-ESTALE);
 imported.fd=c->source.fd;
 e=request(g,DRM_IOCTL_PRIME_FD_TO_HANDLE,&imported);
 if(e)return failure(c,e);
 if(!imported.handle || imported.handle==g->bo[0].handle)return failure(c,-EPROTO);
 if(imported.handle==c->layers.app.handle || imported.handle==c->layers.atlas.handle)return failure(c,-EPROTO);
 g->bo[1].handle=imported.handle;
 ++c->source_imports;
 e=ld_build(&c->source,imported.handle,g->bo[0].handle,&c->packet);
 if(e)return failure(c,e);
 if(c->packet.record.word_count!=1774 || c->packet.nr_bos!=2 || c->packet.nr_relocs!=3)return failure(c,-EPROTO);
 g->state=LT_PREPARED;
 return 0;
}
static int source_retire(struct gp_context *c)
{
 struct lp_context *g;
 int e,error=0;
 if(!c->pending)return 0;
 g=&c->slots[c->pending_slot].owner.gpu;
 if(c->quarantined || g->state==LT_ATTEMPTED || g->state==LT_INFLIGHT || g->state==LT_QUARANTINED)return -EBUSY;
 if(g->fence_fd>=0){int fd=g->fence_fd;
  g->fence_fd=-1;
  e=g->ops.close_fd(g->ops.user,fd);
  if(e)error=e;
  }
 if(g->bo[1].handle){struct drm_gem_close close={g->bo[1].handle,0};
  g->bo[1].handle=0;
  e=request(g,DRM_IOCTL_GEM_CLOSE,&close);
  if(e && !error)error=e;
  }
 if(c->acquire_attempted){c->acquire_attempted=0;
  e=c->producer.release(c->producer.user);
  if(e && !error)error=e;
  ++c->source_releases;
  }
 c->pending=0;
 g->state=LT_ALLOCATED;
 return error;
}
static int submit_packet(struct gp_context *c,struct gp_slot *s,const struct lt_packet *packet)
{
 struct lp_context *g=&s->owner.gpu;
 struct drm_etnaviv_gem_submit submit={0};
 struct sync_file_info fence={0};
 uint64_t stamp,limit;
 int e;
 if(g->fence_fd>=0){int fd=g->fence_fd;g->fence_fd=-1;e=g->ops.close_fd(g->ops.user,fd);if(e)return failure(c,e);}
 submit.pipe=s->result.identity.core;
 submit.exec_state=ETNA_PIPE_2D;
 submit.nr_bos=packet->nr_bos;
 submit.nr_relocs=packet->nr_relocs;
 submit.stream_size=packet->record.word_count*4u;
 submit.bos=(uint64_t)(uintptr_t)packet->bos;
 submit.relocs=(uint64_t)(uintptr_t)packet->relocs;
 submit.stream=(uint64_t)(uintptr_t)packet->record.words;
 submit.flags=ETNA_SUBMIT_FENCE_FD_OUT;
 submit.fence_fd=-1;
 e=tick(c,g,&stamp);
 if(e)return failure(c,e);
 if(stamp>UINT64_MAX-500000000u)return failure(c,-EOVERFLOW);
 limit=stamp+500000000u;
 s->phase=GP_WRITING;
 g->state=LT_ATTEMPTED;
 ++c->submissions;
 e=request(g,DRM_IOCTL_ETNAVIV_GEM_SUBMIT,&submit);
 if(e)return uncertain(c,g,e);
 if(submit.fence_fd<0 || live_fd(c,submit.fence_fd) || submit.fence_fd==c->source.fd)return uncertain(c,g,-EPROTO);
 g->fence_fd=submit.fence_fd;
 g->state=LT_INFLIGHT;
 e=g->ops.wait_fd(g->ops.user,g->fence_fd,limit);
 if(e)return uncertain(c,g,e);
 e=g->ops.request(g->ops.user,g->fence_fd,SYNC_IOC_FILE_INFO,&fence);
 if(e)return uncertain(c,g,e);
 if(fence.status!=1)return uncertain(c,g,-EIO);
 g->state=LT_COMPLETED;
 return 0;
}
int gp_draw(struct gp_context *c,uint32_t slot)
{
 struct gp_slot *s;struct lp_context *g;struct lt_packet combined;const struct lt_packet *packet;int e;
 if(!c || c->failed || c->quarantined || !c->pending || slot!=c->pending_slot || slot>=GP_SLOTS)return -EINVAL;
 s=&c->slots[slot];g=&s->owner.gpu;
 /* Metadata prefetch never grants access to a still-consumed destination. */
 if(s->phase!=GP_FREE)return -EBUSY;
 if(g->state!=LT_PREPARED || !g->bo[0].handle || !g->bo[1].handle)return failure(c,-EPROTO);
 packet=&c->packet;
 if(c->layers.ready){
  combined=c->packet;
  if(c->layers.app.handle){e=gp_overlay_append(&combined,g->bo[0].handle,c->layers.app.handle,0,0);if(e)return failure(c,e);}
  /* Draw platform last, including the transparent none plane. */
  e=gp_overlay_append(&combined,g->bo[0].handle,c->layers.atlas.handle,1,c->glyph);if(e)return failure(c,e);
  packet=&combined;
 }
 e=submit_packet(c,s,packet);if(e)return e;
 s->phase=GP_READY;
 e=source_retire(c);
 return e?failure(c,e):0;
}

int gp_commit(struct gp_context *c,uint32_t slot)
{
 struct gp_slot *s;
 if(!c || c->failed || c->pending || c->cleanup_called || slot>=GP_SLOTS || c->next_index==UINT64_MAX || slot!=c->next_index%GP_SLOTS)return -EINVAL;
 s=&c->slots[slot];
 if(s->phase!=GP_READY)return -EBUSY;
 s->phase=GP_CONSUMER;
 s->generation=c->next_index+1u;
 ++s->commits;
 ++c->next_index;
 return 0;
}
int gp_release(struct gp_context *c,uint32_t slot,uint64_t generation)
{
 struct gp_slot *s;
 if(!c || c->quarantined || c->cleanup_called || slot>=GP_SLOTS)return -EINVAL;
 s=&c->slots[slot];
 if(s->phase!=GP_CONSUMER || s->generation!=generation || s->releases+1u!=s->commits)return failure(c,-EPROTO);
 ++s->releases;
 s->phase=GP_FREE;
 return 0;
}
int gp_cleanup(struct gp_context *c)
{
 int error=0,e;
 if(!c || c->cleanup_called)return -EALREADY;
 if(c->quarantined)return -EBUSY;
 for(unsigned i=0;i<GP_SLOTS;++i)if(c->slots[i].phase==GP_CONSUMER || c->slots[i].owner.gpu.state==LT_ATTEMPTED || c->slots[i].owner.gpu.state==LT_INFLIGHT || c->slots[i].owner.gpu.state==LT_QUARANTINED)return -EBUSY;
 c->cleanup_called=1;
 e=source_retire(c);
 if(e)error=e;
 e=gp_overlay_cleanup(&c->layers,&c->slots[0].owner.gpu);
 if(e && !error)error=e;
 /* Both target handles live in ONE DRM file. Drop every handle while that
  * namespace is open, then close its fd ONCE, before exporter-owner cleanup. */
 for(unsigned i=0;i<GP_SLOTS;++i){struct lp_context *g=&c->slots[i].owner.gpu;
  if(g->bo[0].handle){struct drm_gem_close close={g->bo[0].handle,0};
   g->bo[0].handle=0;
   e=request(g,DRM_IOCTL_GEM_CLOSE,&close);
   if(e && !error)error=e;
   }
 }
 if(c->render_fd>=0){int fd=c->render_fd;
  c->render_fd=-1;
  ++c->render_close_calls;
  e=c->slots[0].owner.gpu.ops.close_fd(c->slots[0].owner.gpu.ops.user,fd);
  if(e && !error)error=e;
  }
 for(unsigned i=0;i<GP_SLOTS;++i)c->slots[i].owner.gpu.fd=-1;
 for(unsigned i=0;i<GP_SLOTS;++i){e=lm_cleanup(&c->slots[i].owner);
  if(e && !error)error=e;
  }
 if(c->setup_complete){c->finish_called=1;
  e=c->producer.finish(c->producer.user,c->eos);
  if(e && !error)error=e;
  }
 if(error)failure(c,error);
 return error;
}
