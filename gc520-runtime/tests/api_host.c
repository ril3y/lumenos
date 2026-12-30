/* SPDX-License-Identifier: MIT */
#include "engine.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned checks,prepare_count;static int prepare_error,alias;
static const struct lt_ops legacy={0},extended={0};static const struct lt_ops *selected;
static const struct lm_owner_ops owner={0};
#define CHECK(c) do{++checks;if(!(c)){fprintf(stderr,"api test line %d\n",__LINE__);exit(2);}}while(0)
const struct lt_ops *ld_linux_ops(void){return &legacy;}
const struct lt_ops *gp_overlay_linux_ops(void){return &extended;}
const struct lm_owner_ops *lm_linux_owner(void){return &owner;}
void gp_init(struct gp_context *c,const struct lt_ops *ops,const struct lm_owner_ops owners[GP_SLOTS],const struct lumenos_gc520_producer *p)
{CHECK(owners[0].user==owner.user && owners[1].user==owner.user);memset(c,0,sizeof(*c));c->producer=*p;selected=ops;}
int gp_cleanup(struct gp_context *c){(void)c;return 0;}
int gp_overlay_prepare(struct gp_layers *l,struct lp_context *g,const void *app,size_t app_bytes,const void *atlas,size_t atlas_bytes)
{CHECK(g && app==(const void *)(uintptr_t)1 && app_bytes==12 && atlas==(const void *)(uintptr_t)2 && atlas_bytes==16);++prepare_count;if(prepare_error)return prepare_error;l->ready=1;l->app.handle=alias?1u:3u;l->atlas.handle=4;return 0;}
static int pull(void *u,uint64_t n,struct lumenos_gc520_source *s,uint64_t *a,uint64_t *b){(void)u;(void)n;(void)s;(void)a;(void)b;return 0;}
static int release(void *u){(void)u;return 0;}
static int finish(void *u,int e){(void)u;(void)e;return 0;}
static int layers(struct lumenos_gc520 *c){return lumenos_gc520_layers(c,(const void *)(uintptr_t)1,12,(const void *)(uintptr_t)2,16);}
int main(void)
{
 struct lumenos_gc520_producer p={.pull=pull,.release=release,.finish=finish};struct lumenos_gc520 *c;
 CHECK(!lumenos_gc520_new(NULL));c=lumenos_gc520_new(&p);CHECK(c && selected==&legacy);CHECK(!lumenos_gc520_close(c));
 c=lumenos_gc520_new_stage(&p);CHECK(c && selected==&extended);
 CHECK(layers(NULL)==-EINVAL && layers(c)==-EINVAL && !prepare_count);c->setup_complete=1;
 c->pending=1;CHECK(layers(c)==-EINVAL && !prepare_count);c->pending=0;c->next_index=1;CHECK(layers(c)==-EINVAL && !prepare_count);c->next_index=0;
 c->cleanup_called=1;CHECK(layers(c)==-EINVAL && !prepare_count);c->cleanup_called=0;c->failed=1;CHECK(layers(c)==-EINVAL && !prepare_count);c->failed=0;
 CHECK(lumenos_gc520_indicator(c,1)==-EINVAL);CHECK(!layers(c) && prepare_count==1);
 for(unsigned i=0;i<3;++i)CHECK(!lumenos_gc520_indicator(c,i) && c->glyph==i);
 CHECK(lumenos_gc520_indicator(c,3)==-EINVAL && lumenos_gc520_indicator(NULL,0)==-EINVAL);c->failed=1;CHECK(lumenos_gc520_indicator(c,0)==-EINVAL);c->failed=0;
 CHECK(!lumenos_gc520_close(c));
 c=lumenos_gc520_new_stage(&p);c->setup_complete=1;prepare_error=-EIO;CHECK(layers(c)==-EIO && c->failed && c->error==-EIO);CHECK(!lumenos_gc520_close(c));prepare_error=0;
 c=lumenos_gc520_new_stage(&p);c->setup_complete=1;c->slots[1].owner.gpu.bo[0].handle=1;alias=1;CHECK(layers(c)==-EPROTO && c->quarantined && c->failed && c->error==-EPROTO);CHECK(!lumenos_gc520_close(c));
 printf("{\"assertions\":%u,\"device_execution\":false,\"pass\":true}\n",checks);return 0;
}
