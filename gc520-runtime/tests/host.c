/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "engine.h"
#include "native-fakes.h"
struct suite;
struct bridge {struct suite *suite;unsigned index;};
struct suite {
 struct fake f[2];struct lx_context shadow[2];struct bridge bridge[2];struct gp_context *ring;
 unsigned calls,fail_at,hit,finished,finish_full,alias,render_opens,render_closes,not_ready,partial_again;
 uint64_t eof_after;
 uint64_t time;uint8_t *targets[2],*source;
 unsigned layers,layer_submits,layer_order[2];
};
static int step(struct bridge *b)
{struct suite *s=b->suite;++s->calls;if(s->calls==s->fail_at){++s->hit;return -EIO;}return 0;}
static int shift(const struct bridge *b){return (int)b->index*100;}
static struct fake *which(struct bridge *b){return &b->suite->f[b->index];}
static int w_open(void *u,const char *path)
{struct bridge *b=u;struct suite *s=b->suite;int e;if(step(b))return -EIO;e=open_render(&s->f[0],path);if(e>=0){s->f[1].render_live=1;++s->render_opens;}return e;}
static int w_close(void *u,int fd)
{struct bridge *b=u;struct suite *s=b->suite;if(step(b))return -EIO;
 if(fd==7){int e=close_render(&s->f[0],7);int other=close_render(&s->f[1],7);++s->render_closes;return e?e:other;}
 return close_render(&s->f[fd>=100?1:0],fd>=100?fd-100:fd);
}
static int w_request(void *u,int fd,unsigned long op,void *arg)
{
 struct bridge *b=u;struct suite *s=b->suite;unsigned slot=0;struct fake *f;int e;if(step(b))return -EIO;
 if(op==SYNC_IOC_FILE_INFO){slot=fd>=100?1u:0u;return request(&s->f[slot],fd-(int)slot*100,op,arg);}
 if(fd!=7)return -EPROTO;
 if(op==DRM_IOCTL_PRIME_FD_TO_HANDLE){struct drm_prime_handle copy=*(struct drm_prime_handle *)arg;slot=copy.fd>=100?1u:0u;copy.fd-=(int)slot*100;
  if(copy.fd==50 && 1){
   f=&s->f[slot];
   if(copy.flags || copy.handle || !f->source_live || f->source_import || f->snapshots)return bad(f);
   copy.handle=12;f->source_import=1;++f->imports;e=0;
  }else e=request(&s->f[slot],7,op,&copy);
  ((struct drm_prime_handle *)arg)->handle=copy.handle?copy.handle+slot*100u:0;return e;}
 if(op==DRM_IOCTL_GEM_CLOSE){struct drm_gem_close copy=*(struct drm_gem_close *)arg;slot=copy.handle>=100u?1u:0u;copy.handle-=slot*100u;return request(&s->f[slot],7,op,&copy);}
 if(op==DRM_IOCTL_ETNAVIV_GEM_SUBMIT){struct drm_etnaviv_gem_submit *a=arg,copy=*a;struct drm_etnaviv_gem_submit_bo bos[2];unsigned old;
  slot=s->ring->pending_slot;f=&s->f[slot];old=f->submits;memcpy(bos,(void *)(uintptr_t)a->bos,sizeof(bos));
  if(s->layers){
   const struct drm_etnaviv_gem_submit_bo *all=(void *)(uintptr_t)a->bos;
   const struct drm_etnaviv_gem_submit_reloc *relocs=(void *)(uintptr_t)a->relocs;
   struct lt_packet app,atlas;const uint32_t *words=(void *)(uintptr_t)a->stream;
   CHECK(a->nr_bos==4 && a->nr_relocs==7 && all[2].handle==13 && all[3].handle==14);
   CHECK(!gp_overlay_packet(11u+slot*100u,13,0,0,&app) && !gp_overlay_packet(11u+slot*100u,14,1,2,&atlas));
   CHECK(a->stream_size==(1774u+app.record.word_count+atlas.record.word_count)*4u &&
    !memcmp(words,s->ring->packet.record.words,1774u*4u) &&
    !memcmp(words+1774u,app.record.words,(size_t)app.record.word_count*4u) &&
    !memcmp(words+1774u+app.record.word_count,atlas.record.words,(size_t)atlas.record.word_count*4u));
   CHECK(relocs[3].reloc_idx==2 && relocs[4].reloc_idx==1 && relocs[5].reloc_idx==3 && relocs[6].reloc_idx==1);
   s->layer_order[0]=13;s->layer_order[1]=14;s->layer_submits=2;
   copy.nr_bos=2;copy.nr_relocs=3;copy.stream_size=1774u*4u;
  }
  for(unsigned i=0;i<2;++i)bos[i].handle-=slot*100u;
  copy.bos=(uint64_t)(uintptr_t)bos;
  f->submits=0;f->completed=0;e=request(f,7,op,&copy);f->submits+=old;a->fence_fd=copy.fence_fd>=0?copy.fence_fd+(int)slot*100:copy.fence_fd;return e;}
 return request(&s->f[0],7,op,arg);
}
static int w_map(void *u,int fd,uint64_t off,size_t bytes,void **out)
{struct bridge *b=u;return map_render(which(b),fd-shift(b),off,bytes,out);}
static int w_unmap(void *u,void *map,size_t bytes)
{struct bridge *b=u;return unmap_render(which(b),map,bytes);}
static int w_now(void *u,uint64_t *out)
{struct bridge *b=u;struct suite *s=b->suite;if(step(b))return -EIO;s->time+=1000000;which(b)->now=s->time-1000000;return now(which(b),out);}
static int w_wait(void *u,int fd,uint64_t deadline)
{struct bridge *b=u;if(step(b))return -EIO;return wait_fd(&b->suite->f[fd>=100?1:0],fd>=100?fd-100:fd,deadline);}
static int w_owner_open(void *u,const char *path)
{struct bridge *b=u;int e;if(step(b))return -EIO;e=open_owner(which(b),path);return e<0?e:e+shift(b);}
static int w_owner_request(void *u,int fd,unsigned long op,void *arg)
{
 struct bridge *b=u;int e;if(step(b))return -EIO;e=request_owner(which(b),fd-shift(b),op,arg);
 if(!e && op==DRM_IOCTL_PRIME_HANDLE_TO_FD)((struct drm_prime_handle *)arg)->fd+=shift(b);
 return e;
}
static int w_owner_map(void *u,int fd,uint64_t off,size_t bytes,void **out)
{struct bridge *b=u;if(step(b))return -EIO;return map_owner(which(b),fd-shift(b),off,bytes,out);}
static int w_owner_unmap(void *u,void *map,size_t bytes)
{struct bridge *b=u;if(step(b))return -EIO;return unmap_owner(which(b),map,bytes);}
static int w_owner_close(void *u,int fd)
{struct bridge *b=u;if(step(b))return -EIO;return close_owner(which(b),fd-shift(b));}
static int w_extent(void *u,int fd,uint64_t *bytes,uint64_t *dev,uint64_t *ino)
{struct bridge *b=u;int e;if(step(b))return -EIO;e=extent(which(b),fd-shift(b),bytes,dev,ino);if(!e && !b->suite->alias)*ino+=b->index;return e;}
static int w_sync(void *u,int fd,uint64_t flags)
{struct bridge *b=u;if(step(b))return -EIO;return sync_owner(which(b),fd-shift(b),flags);}
static void w_barrier(void *u){struct bridge *b=u;barrier(which(b));}
static int w_acquire(void *u,uint64_t index,struct ld_source *source,uint64_t *pts,uint64_t *generation)
{
 struct suite *s=u;struct bridge *b=&s->bridge[s->ring->pending_slot];struct fake *f=which(b);int e;if(step(b))return -EIO;
 if(s->not_ready){--s->not_ready;return -EAGAIN;}
 if(s->eof_after && index>=s->eof_after)return LUMENOS_GC520_EOS;
 f->snapshots=0;e=acquire(f,source);if(source->fd>=0)source->fd+=shift(b);
 *pts=(uint64_t)index*1000000000u/60u;*generation=(uint64_t)index+1u;return s->partial_again?-EAGAIN:e;
}
static int w_release(void *u)
{
 struct suite *s=u;struct bridge *b=&s->bridge[s->ring->pending_slot];struct fake *f=which(b);int target,e;
 if(step(b))return -EIO;
 target=f->target_import;f->target_import=0;
 e=release(f);f->target_import=target;return e;
}
static int w_finish(void *u,int full)
{struct suite *s=u;if(step(&s->bridge[0]))return -EIO;++s->finished;s->finish_full=full?1u:0u;return 0;}
static void setup_ring(struct suite *s,struct gp_context *c,uint8_t *a,uint8_t *b,uint8_t *expected)
{
 struct lt_ops gpu;struct lm_owner_ops owner[2];struct lumenos_gc520_producer producer={s,w_acquire,w_release,w_finish};
 memset(s,0,sizeof(*s));s->ring=c;s->targets[0]=a;s->targets[1]=b;s->time=1000000000;
 for(unsigned i=0;i<2;++i){struct bridge *v=&s->bridge[i];struct fake *f=&s->f[i];v->suite=s;v->index=i;
  f->data[0]=s->targets[i];f->context=&s->shadow[i];f->status=1;s->shadow[i].expected=expected;
  owner[i]=(struct lm_owner_ops){v,w_owner_open,w_owner_request,w_owner_map,w_owner_unmap,w_owner_close,w_extent,w_sync,w_barrier};
 }
 gpu=(struct lt_ops){.user=&s->bridge[0],.open_render=w_open,.close_fd=w_close,.request=w_request,.map=w_map,.unmap=w_unmap,.now_ns=w_now,.wait_fd=w_wait};
 gp_init(c,&gpu,owner,&producer);
}
static int first_job(struct gp_context *c)
{int e=gp_setup(c);if(!e)e=gp_prefetch(c,0,0);if(!e)e=gp_draw(c,0);return e;}
int main(void)
{
 struct suite s;struct gp_context *c=malloc(sizeof(*c));uint8_t *a=malloc(LM_TARGET_BYTES),*b=malloc(LM_TARGET_BYTES),*expected=calloc(1,LM_TARGET_BYTES);unsigned setup_calls,job_calls,cleanup_calls;
 CHECK(c && a && b && expected);
 memset(a,0x7b,LM_TARGET_BYTES);memset(b,0x7b,LM_TARGET_BYTES);
 setup_ring(&s,c,a,b,expected);CHECK(!gp_setup(c));setup_calls=s.calls;
 CHECK(!memcmp(a,expected,LM_TARGET_BYTES) && !memcmp(b,expected,LM_TARGET_BYTES));
 CHECK(s.render_opens==1 && c->slots[0].owner.gpu.fd==c->slots[1].owner.gpu.fd);
 CHECK(!gp_prefetch(c,0,0) && !gp_draw(c,0));job_calls=s.calls;
 CHECK(c->source_imports==1 && c->source_releases==1 && !s.f[0].source_live && s.f[0].target_import);
 CHECK(!gp_commit(c,0) && gp_cleanup(c)==-EBUSY && !c->cleanup_called);
 CHECK(!gp_prefetch(c,1,1) && !gp_draw(c,1) && !gp_commit(c,1));
 for(uint64_t i=2;i<1001u;++i){uint32_t slot=(uint32_t)(i%2u);unsigned n=s.f[slot].submits;
  CHECK(!gp_prefetch(c,slot,i));CHECK(gp_draw(c,slot)==-EBUSY && s.f[slot].submits==n);
  CHECK(!gp_release(c,slot,i-1u) && !gp_draw(c,slot) && !gp_commit(c,slot));}
 CHECK(c->submissions==1001 && c->source_imports==1001 && c->source_releases==1001 && c->next_index==1001);
 s.eof_after=1001;CHECK(gp_prefetch(c,1,1001)==LUMENOS_GC520_EOS && c->eos && !c->pending && !c->failed);
 CHECK(!gp_release(c,0,1001) && !gp_release(c,1,1000) && !gp_cleanup(c));
 CHECK(s.finished==1 && s.finish_full==1 && s.render_closes==1 && s.f[0].destroys==1 && s.f[1].destroys==1);
 CHECK(s.f[0].reads+s.f[1].reads+s.f[0].writes+s.f[1].writes+s.f[0].maps+s.f[1].maps+s.f[0].allocs+s.f[1].allocs+s.f[0].read_start+s.f[1].read_start==0);
 CHECK(!s.f[0].bad && !s.f[1].bad);
 for(unsigned at=1;at<=job_calls;++at){unsigned n;setup_ring(&s,c,a,b,expected);s.fail_at=at;
  CHECK(first_job(c)!=0 && s.hit && c->submissions<=1);
  if(c->quarantined){n=s.calls;CHECK(gp_cleanup(c)==-EBUSY && s.calls==n && !s.finished && s.f[0].owner_bo && s.f[1].owner_bo && s.f[0].source_live);}
  else (void)gp_cleanup(c);
 }
 setup_ring(&s,c,a,b,expected);CHECK(!first_job(c) && !gp_cleanup(c));cleanup_calls=s.calls-job_calls;
 for(unsigned at=job_calls+1;at<=job_calls+cleanup_calls;++at){setup_ring(&s,c,a,b,expected);CHECK(!first_job(c));s.fail_at=at;CHECK(gp_cleanup(c)!=0 && c->cleanup_called && s.hit && c->failed);}
 for(int fault=1;fault<=5;++fault){setup_ring(&s,c,a,b,expected);s.f[0].invalid_fence=fault;CHECK(first_job(c)!=0 && c->quarantined && gp_cleanup(c)==-EBUSY);}
 for(int status=-1;status<=0;++status){setup_ring(&s,c,a,b,expected);s.f[0].status=status;CHECK(first_job(c)!=0 && c->quarantined && gp_cleanup(c)==-EBUSY);}
 for(int word=1;word<=13;++word){setup_ring(&s,c,a,b,expected);s.f[0].feature=word;CHECK(gp_setup(c)==-ENODEV && !c->submissions);(void)gp_cleanup(c);}
 setup_ring(&s,c,a,b,expected);s.f[0].customer=1;CHECK(gp_setup(c)==-ENODEV && !s.f[0].owner_allocs);(void)gp_cleanup(c);
 setup_ring(&s,c,a,b,expected);s.f[0].partial=1;CHECK(first_job(c)==-EIO && !c->submissions);CHECK(!gp_cleanup(c) && c->source_releases==1);
 setup_ring(&s,c,a,b,expected);s.alias=1;CHECK(gp_setup(c)==-ESTALE && !c->submissions);(void)gp_cleanup(c);
 setup_ring(&s,c,a,b,expected);CHECK(!gp_setup(c));s.not_ready=2;CHECK(gp_prefetch(c,0,0)==-EAGAIN && !c->pending && !c->failed && !c->source_releases);CHECK(gp_prefetch(c,0,0)==-EAGAIN);CHECK(!gp_prefetch(c,0,0) && !gp_draw(c,0) && !gp_cleanup(c));
 setup_ring(&s,c,a,b,expected);CHECK(!gp_setup(c));s.partial_again=1;CHECK(gp_prefetch(c,0,0)==-EPROTO && c->failed && !c->submissions);CHECK(!gp_cleanup(c));
 setup_ring(&s,c,a,b,expected);CHECK(!first_job(c) && !gp_commit(c,0));CHECK(gp_release(c,0,9)==-EPROTO && gp_cleanup(c)==-EBUSY);CHECK(!gp_release(c,0,1));(void)gp_cleanup(c);
 /* Stage order: CSC completion, app OVER completion, then platform OVER.
  * Static layer storage lifetime/fault cleanup is covered by overlay_host. */
 setup_ring(&s,c,a,b,expected);s.layers=1;c->layers.ready=1;c->layers.app.handle=13;c->layers.atlas.handle=14;c->glyph=2;
 CHECK(!first_job(c) && c->submissions==1 && s.layer_submits==2 && s.layer_order[0]==13 && s.layer_order[1]==14 && c->source_releases==1);
 c->layers=(struct gp_layers){0};CHECK(!gp_cleanup(c));
 printf("{\"pass\":true,\"assertions\":%u,\"setup_callbacks\":%u,\"setup_plus_job_callbacks\":%u,\"cleanup_callbacks\":%u,\"policy_frames\":1001,\"device_execution\":false,\"source_oracle_reads\":0}\n",checks,setup_calls,job_calls,cleanup_calls);
 free(c);free(a);free(b);free(expected);return 0;
}
