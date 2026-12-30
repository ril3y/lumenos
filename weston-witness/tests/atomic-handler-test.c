/* Host-only: actual patched kms.c callback, no DRM ioctls or compositor start.
 * drm_output_update_complete is a terminal spy; full check also compiles/links
 * the real drm.c implementation into drm-backend.so. */
#include <assert.h>
#include <stdarg.h>
#include "libweston/backend-drm/kms.c"
static unsigned completed, emitted, cancelled;
static unsigned event_crtc = 17, event_seq = 41;
static void *event_data;
static bool recurse;
static struct drm_device *nested_device;
static void capture_noop(struct weston_compositor *c, struct weston_output *o, struct lww_scene *s, uint32_t p) {(void)c;(void)o;(void)s;(void)p;}
static void cancel_spy(struct weston_compositor *c,const struct lww_scene *s,const char *r) {(void)c;(void)s;(void)r;cancelled++;}
static void present_spy(struct weston_compositor *c,struct weston_output *o,const struct lww_scene *s,const struct lww_event *e) {(void)c;(void)o;(void)s;assert(e->sequence==event_seq);emitted++;}
static struct lww_api api={LWW_ABI,sizeof(struct lww_scene),capture_noop,cancel_spy,present_spy};
WL_EXPORT const void *weston_plugin_api_get(struct weston_compositor *c,const char *name,size_t size) {(void)c;assert(!strcmp(name,LWW_API));assert(size==sizeof(api));return &api;}
void drm_output_update_complete(struct drm_output *o,uint32_t f,unsigned int s,unsigned int u) {(void)f;assert(s==10&&u==20);assert(!o->atomic_complete_pending);completed++;}
struct drm_crtc *drm_crtc_find(struct drm_device *d,uint32_t id) {struct drm_crtc *c;wl_list_for_each(c,&d->crtc_list,link)if(c->crtc_id==id)return c;return NULL;}
bool drm_writeback_should_wait_completion(struct drm_writeback_state *s) {(void)s;return false;}
void weston_compositor_read_presentation_clock(struct weston_compositor *c,struct timespec *t) {(void)c;t->tv_sec=10;t->tv_nsec=20000;}
int weston_log_scope_printf(struct weston_log_scope *scope,const char *fmt,...) {(void)scope;(void)fmt;return 0;}
int drmHandleEvent(int fd,drmEventContextPtr ctx) {
 struct lww_dispatch_scope *outer=lww_dispatch;
 if(recurse){recurse=false;on_drm_input(nested_device->drm.fd,0,nested_device);assert(lww_dispatch==outer);}
 ctx->page_flip_handler2(fd,event_seq,10,20,event_crtc,event_data);return 0;
}
static void setup(struct drm_device *d,struct drm_backend *b,struct weston_compositor *c,struct drm_crtc *crtc,struct drm_output *o,struct drm_output_state *s) {
 memset(d,0,sizeof(*d));memset(b,0,sizeof(*b));memset(c,0,sizeof(*c));memset(crtc,0,sizeof(*crtc));memset(o,0,sizeof(*o));memset(s,0,sizeof(*s));
 wl_list_init(&d->crtc_list);d->drm.fd=77;d->atomic_modeset=true;d->backend=b;b->compositor=c;c->presentation_clock=CLOCK_MONOTONIC;
 crtc->crtc_id=17;crtc->output=o;wl_list_insert(&d->crtc_list,&crtc->link);o->device=d;o->base.enabled=true;o->base.compositor=c;o->state_cur=s;o->atomic_complete_pending=true;
 s->output=o;s->dpms=WESTON_DPMS_ON;s->witness.abi=LWW_ABI;s->witness.serial=3;s->witness.valid=1;s->witness.render_path=LWW_RENDERED;
 completed=emitted=cancelled=0;event_crtc=17;api.abi=LWW_ABI;
}
static uintptr_t token(struct drm_device *d,struct drm_output *o,struct drm_output_state *s,uint32_t crtc) {
 struct lww_commit_entry e={.crtc=crtc,.output=(uintptr_t)o,.state=(uintptr_t)s,.scene=s->witness};
 uintptr_t t=lww_reserve(d,d->drm.fd,&e,1);assert(t);assert(lww_submitted(t,1));return t;
}
int main(void) {
 struct drm_device d,foreign;struct drm_backend b;struct weston_compositor c;struct drm_crtc crtc;struct drm_output o;struct drm_output_state s,wrong;
 struct lww_dispatch_scope inconsistent;
 setup(&d,&b,&c,&crtc,&o,&s);event_data=(void *)token(&d,&o,&s,17);on_drm_input(77,0,&d);assert(completed==1&&emitted==1&&!o.atomic_complete_pending&&o.base.msc==41);
 setup(&d,&b,&c,&crtc,&o,&s);event_data=(void *)((uintptr_t)0xffff1);on_drm_input(77,0,&d);assert(completed==1&&emitted==0&&cancelled==1&&!o.atomic_complete_pending);
 setup(&d,&b,&c,&crtc,&o,&s);foreign=d;foreign.drm.fd=78;event_data=(void *)token(&foreign,&o,&s,17);on_drm_input(77,0,&d);assert(completed==1&&emitted==0&&!o.atomic_complete_pending);lww_device_destroy(&foreign);
 /* Equal fd values do not authorize another device's cookie. */
 setup(&d,&b,&c,&crtc,&o,&s);foreign=d;event_data=(void *)token(&foreign,&o,&s,17);on_drm_input(77,0,&d);assert(completed==1&&emitted==0&&!o.atomic_complete_pending);lww_device_destroy(&foreign);
 /* Synthetic inconsistent dispatch scopes independently exercise both guards.
  * No actual DRM descriptor or kernel event is created by these cases. */
 setup(&d,&b,&c,&crtc,&o,&s);event_data=(void *)token(&d,&o,&s,17);inconsistent=(struct lww_dispatch_scope){.device=&d,.fd=78,.witness_allowed=true};lww_dispatch=&inconsistent;atomic_flip_handler(77,event_seq,10,20,17,event_data);assert(completed==0&&emitted==0&&o.atomic_complete_pending);lww_dispatch=NULL;lww_device_destroy(&d);
 setup(&d,&b,&c,&crtc,&o,&s);event_data=(void *)token(&d,&o,&s,17);d.drm.fd=78;inconsistent=(struct lww_dispatch_scope){.device=&d,.fd=77,.witness_allowed=true};lww_dispatch=&inconsistent;atomic_flip_handler(77,event_seq,10,20,17,event_data);assert(completed==0&&emitted==0&&o.atomic_complete_pending);lww_dispatch=NULL;lww_device_destroy(&d);
 setup(&d,&b,&c,&crtc,&o,&s);wrong=s;event_data=(void *)token(&d,&o,&wrong,17);on_drm_input(77,0,&d);assert(completed==1&&emitted==0&&!o.atomic_complete_pending);
 setup(&d,&b,&c,&crtc,&o,&s);event_data=(void *)token(&d,&o,&s,99);on_drm_input(77,0,&d);assert(completed==1&&emitted==0&&!o.atomic_complete_pending);lww_device_destroy(&d);
 setup(&d,&b,&c,&crtc,&o,&s);event_crtc=99;event_data=(void *)token(&d,&o,&s,17);on_drm_input(77,0,&d);assert(completed==0&&emitted==0&&o.atomic_complete_pending);lww_device_destroy(&d);
 setup(&d,&b,&c,&crtc,&o,&s);event_data=(void *)token(&d,&o,&s,17);api.abi=1;on_drm_input(77,0,&d);assert(completed==1&&emitted==0&&!o.atomic_complete_pending);
 setup(&d,&b,&c,&crtc,&o,&s);o.atomic_complete_pending=false;event_data=(void *)token(&d,&o,&s,17);on_drm_input(77,0,&d);assert(completed==0&&emitted==0);
 setup(&d,&b,&c,&crtc,&o,&s);nested_device=&d;recurse=true;event_data=(void *)token(&d,&o,&s,17);on_drm_input(77,0,&d);assert(completed==1&&emitted==0&&!o.atomic_complete_pending&&lww_dispatch==NULL);
 puts("actual kms atomic callback: valid/missing/mismatched/unknown/old ABI/nested PASS");return 0;
}
