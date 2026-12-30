/* SPDX-License-Identifier: MIT; host-only tests, no compositor/GPU/device execution. */
#include "witness-abi.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static struct lww_scene scene(uint64_t serial)
{
 struct lww_scene s={.abi=LWW_ABI,.valid=1,.serial=serial,.capture_ns=100,.views=1,.clients=1,.connection=1,.output_generation=1,.render_path=LWW_RENDERED};
 s.mapped[0]=(struct lww_identity){.client=1,.pid=100,.uid=1000,.gid=1000,.starttime=200};s.view[0].client=1;return s;
}
int main(void)
{
 int device=0;struct lww_commit_entry entries[2]={0};struct lww_taken out;
 struct lww_event event={.presented_ns=300,.msc=10,.sequence=10,.flags=7,.clock_id=CLOCK_MONOTONIC};
 uint64_t first,second,tokens[LWW_COOKIES];size_t i;
 entries[0]=(struct lww_commit_entry){.crtc=11,.output=1,.state=2,.scene=scene(1)};
 entries[1]=(struct lww_commit_entry){.crtc=12,.output=3,.state=4,.scene=scene(2)};
 first=lww_reserve(&device,8,entries,2);assert(first&1u);assert(!lww_take(first,8,11,&out));
 assert(lww_submitted(first,200));assert(!lww_submitted(first,201));
 entries[0].scene.serial=99; /* Immutable snapshot, never current mutable scene. */
 assert(!lww_take(first,9,11,&out));assert(!lww_take(first,8,13,&out));
 assert(lww_take(first,8,11,&out));assert(out.device==&device&&out.entry.scene.serial==1);
 assert(lww_presentable(&out.entry.scene,&event));
 assert(!lww_take(first,8,11,&out));assert(lww_take(first,8,12,&out));assert(!lww_take(first,8,12,&out));
 second=lww_reserve(&device,8,entries,1);assert(second!=first);assert(lww_submitted(second,200));
 assert(!lww_take(first,8,11,&out));assert(lww_take(second,8,11,&out));
 first=lww_reserve(&device,8,entries,1);assert(lww_submitted(first,200));lww_cancel(first);
 assert(!lww_take(first,8,11,&out)); /* failed or cancelled ioctl */
 for(i=0;i<LWW_COOKIES;i++){tokens[i]=lww_reserve(&device,8,entries,1);assert(tokens[i]);assert(lww_submitted(tokens[i],200));}
 assert(!lww_reserve(&device,8,entries,1)); /* no eviction or fallback proof on saturation */
 lww_device_destroy(&device);
 for(i=0;i<LWW_COOKIES;i++)assert(!lww_take(tokens[i],8,11,&out));
 second=lww_reserve(&device,8,entries,1);assert(second);assert(lww_submitted(second,200));
 assert(!lww_take(tokens[0],8,11,&out));assert(lww_take(second,8,11,&out));
 entries[1].crtc=entries[0].crtc;assert(!lww_reserve(&device,8,entries,2));
 assert(!lww_reserve(&device,8,entries,0));assert(!lww_reserve((void*)1,8,entries,1));
 out.entry.scene=scene(5);out.entry.scene.submit_ns=200;
 assert(lww_presentable(&out.entry.scene,&event));
 event.clock_id=CLOCK_REALTIME;assert(!lww_presentable(&out.entry.scene,&event));event.clock_id=CLOCK_MONOTONIC;
 event.flags=0x80000007u;assert(!lww_presentable(&out.entry.scene,&event));event.flags=0x40000007u;assert(!lww_presentable(&out.entry.scene,&event));event.flags=3;assert(!lww_presentable(&out.entry.scene,&event));event.flags=7;
 event.presented_ns=199;assert(!lww_presentable(&out.entry.scene,&event));event.presented_ns=300;
 out.entry.scene.abi=1;assert(!lww_presentable(&out.entry.scene,&event));out.entry.scene.abi=LWW_ABI;
 out.entry.scene.render_path=0;assert(!lww_presentable(&out.entry.scene,&event));out.entry.scene.render_path=LWW_RENDERED;
 out.entry.scene.finished=1;assert(!lww_presentable(&out.entry.scene,&event));out.entry.scene.finished=0;
 out.entry.scene.valid=0;assert(!lww_presentable(&out.entry.scene,&event));out.entry.scene.valid=1;
 out.entry.scene.views=LWW_VIEWS+1;assert(!lww_presentable(&out.entry.scene,&event));out.entry.scene.views=1;
 out.entry.scene.clients=LWW_CLIENTS+1;assert(!lww_presentable(&out.entry.scene,&event));
 lww_test_set_next(UINTPTR_MAX>>1);first=lww_reserve(&device,8,entries,1);assert(first);lww_cancel(first);
 assert(!lww_reserve(&device,8,entries,1)); /* terminal token exhaustion, never wrap/reuse */
 printf("bounded cookie/capture/presentation negatives PASS; scene=%zu cookie-budget<%zu\n",sizeof(struct lww_scene),(size_t)LWW_COOKIES*LWW_CRTCS*(sizeof(struct lww_commit_entry)+16));
 return 0;
}
