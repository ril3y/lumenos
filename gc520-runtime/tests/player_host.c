/* SPDX-License-Identifier: MIT */
/* CPU-only callback/IPC-state stubs. Device main and unused adapter functions
 * are discarded at link; no socket, GPU, codec or Wayland connection exists. */
#define _GNU_SOURCE
#include <poll.h>
#include <time.h>
static int fake_clock_gettime(clockid_t,struct timespec *);
static int fake_poll(struct pollfd *,nfds_t,int);
#define poll fake_poll
#define clock_gettime fake_clock_gettime
#define GP_NO_MAIN 1
#include "../src/player.c"
#undef poll
#undef clock_gettime
#undef main
static unsigned clock_calls,fail_clock_at;
static unsigned checks,dispatch_calls,prepare_calls,cancel_calls,flush_calls,read_calls,poll_calls;
static int dispatch_error,read_error,flush_block,interrupt_once;
static uint32_t ready;
static struct client *teardown;static struct player *stream;
static unsigned pending_sync,sync_count,event_count,events[32],surface_gone,release_sent,fail_role_wait,early_release;
const struct wl_interface wl_callback_interface={"mock_callback",1,0,NULL,0,NULL};
const struct wl_interface wl_output_interface={"wl_output_interface",1,0,NULL,0,NULL};
const struct wl_interface wl_compositor_interface={"wl_compositor_interface",1,0,NULL,0,NULL};
const struct wl_interface xdg_wm_base_interface={"xdg_wm_base_interface",1,0,NULL,0,NULL};
const struct wl_interface zwp_linux_dmabuf_v1_interface={"zwp_linux_dmabuf_v1_interface",1,0,NULL,0,NULL};
const struct wl_interface wp_presentation_interface={"wp_presentation_interface",1,0,NULL,0,NULL};

static void event(unsigned value){if(event_count>=32)abort();events[event_count++]=value;}

static short requested_events;
#define CHECK(c) do{++checks;if(!(c)){fprintf(stderr,"mock failure line %d\n",__LINE__);exit(2);}}while(0)
static int fake_clock_gettime(clockid_t id,struct timespec *t)
{
 if(id!=CLOCK_MONOTONIC)abort();
 ++clock_calls;
 if(clock_calls==fail_clock_at){errno=EIO;return -1;}
 t->tv_sec=(time_t)(100u+clock_calls/1000u);t->tv_nsec=(long)(clock_calls%1000u)*1000000L;return 0;
}
int wl_display_dispatch_pending(struct wl_display *d)
{
 (void)d;++dispatch_calls;if(dispatch_error)return -1;
 if(teardown){
  if(pending_sync){pending_sync=0;++sync_count;event(20u+sync_count);sync_done(teardown,(struct wl_callback *)(uintptr_t)22,0);}
  else if(surface_gone && sync_count>=2 && stream){
   if(fail_role_wait)return -1;
   for(unsigned i=0;i<2;++i)if(!stream->buffers[i].free){
    CHECK(stream->buffers[i].proxy!=NULL);released(&stream->buffers[i],stream->buffers[i].proxy);release_sent|=1u<<i;event(30u+i);break;
   }
  }
 }
 return 0;
}
int wl_display_prepare_read(struct wl_display *d){(void)d;++prepare_calls;return 0;}
int wl_display_flush(struct wl_display *d){(void)d;++flush_calls;if(flush_block){errno=EAGAIN;return -1;}return 0;}
void wl_display_cancel_read(struct wl_display *d){(void)d;++cancel_calls;}
int wl_display_get_fd(struct wl_display *d){(void)d;return 91;}
int wl_display_read_events(struct wl_display *d){(void)d;++read_calls;ready=1;return read_error?-1:0;}
static int fake_poll(struct pollfd *fds,nfds_t count,int timeout)
{(void)timeout;++poll_calls;if(count!=1 || fds[0].fd!=91)abort();requested_events=fds[0].events;
 if(interrupt_once){interrupt_once=0;errno=EINTR;return -1;}fds[0].revents=POLLIN;return 1;}
uint32_t wl_proxy_get_version(struct wl_proxy *p){(void)p;return 1;}
void wl_proxy_destroy(struct wl_proxy *p){(void)p;}
int wl_proxy_add_listener(struct wl_proxy *p,void (**implementation)(void),void *data)
{(void)implementation;(void)data;if(teardown && p==(struct wl_proxy *)(uintptr_t)22){pending_sync=1;return 0;}return -1;}

struct wl_proxy *wl_proxy_marshal_flags(struct wl_proxy *proxy,uint32_t opcode,const struct wl_interface *interface,uint32_t version,uint32_t flags,...)
{
 (void)interface;(void)version;(void)flags;
 if(!teardown)return NULL;
 if(proxy==(struct wl_proxy *)teardown->display){CHECK(opcode==WL_DISPLAY_SYNC);event(10u+sync_count);return (struct wl_proxy *)(uintptr_t)22;}
 if(proxy==(struct wl_proxy *)(uintptr_t)11){
  if(opcode==WL_SURFACE_ATTACH)event(1);
  else if(opcode==WL_SURFACE_COMMIT)event(2);
  else if(opcode==WL_SURFACE_DESTROY){event(5);surface_gone=1;}
  else abort();
 }else if(proxy==(struct wl_proxy *)(uintptr_t)12){event(3);CHECK(!release_sent || early_release);}
 else if(proxy==(struct wl_proxy *)(uintptr_t)13){event(4);}
 else if(proxy==(struct wl_proxy *)(uintptr_t)14){event(6);CHECK(release_sent&1u);}
 else if(proxy==(struct wl_proxy *)(uintptr_t)24){event(7);CHECK(release_sent&2u);}
 else if(proxy==(struct wl_proxy *)(uintptr_t)31){event(8);}
 else abort();
 return NULL;
}
static void reset_stub(void)
{clock_calls=fail_clock_at=0;dispatch_error=read_error=flush_block=interrupt_once=0;ready=0;stopped=0;dispatch_calls=prepare_calls=cancel_calls=flush_calls=read_calls=poll_calls=0;requested_events=0;teardown=NULL;stream=NULL;pending_sync=sync_count=event_count=surface_gone=release_sent=fail_role_wait=early_release=0;}

int lumenos_gc520_release(struct lumenos_gc520 *c,uint32_t slot,uint64_t generation)
{(void)c;CHECK(slot<2 && generation==slot+1u);return 0;}
static void setup_player(struct player *p)
{
 *p=(struct player){0};stream=p;teardown=&p->b;
 p->b.display=(struct wl_display *)(uintptr_t)15;p->b.surface=(struct wl_surface *)(uintptr_t)11;
 p->b.top=(struct xdg_toplevel *)(uintptr_t)12;p->b.xdg=(struct xdg_surface *)(uintptr_t)13;p->b.lease.commit_attempted=1;
 for(unsigned i=0;i<2;++i)p->buffers[i]=(struct buffer){p,(struct wl_buffer *)(uintptr_t)(14u+10u*i),i,0,i+1u};
}
int main(void)
{
 struct player p;unsigned clocks;
 static const unsigned expected[]={1,2,10,21,3,4,5,11,22,30,31,6,7,12,23};
 (void)&play;(void)&stop_signal;
 reset_stub();setup_player(&p);CHECK(detach_player(&p)==0);
 CHECK(event_count==sizeof(expected)/sizeof(expected[0]) && !memcmp(events,expected,sizeof(expected)));
 CHECK(p.roles_done && p.buffers_destroyed && p.b.restored_sync && p.buffers[0].free && p.buffers[1].free);
 clocks=clock_calls;
 for(unsigned at=1;at<=clocks;++at){reset_stub();setup_player(&p);fail_clock_at=at;CHECK(detach_player(&p)!=0 || p.b.event_clock_error);}
 reset_stub();setup_player(&p);fail_role_wait=1;CHECK(detach_player(&p)==-EIO);
 CHECK(p.buffers[0].proxy && p.buffers[1].proxy && !p.b.restored_sync);
 reset_stub();setup_player(&p);early_release=1;released(&p.buffers[0],p.buffers[0].proxy);release_sent=1;
 CHECK(detach_player(&p)==0);
 reset_stub();setup_player(&p);released(&p.buffers[0],p.buffers[0].proxy);released(&p.buffers[0],p.buffers[0].proxy);CHECK(p.b.fatal==-EPROTO);
 reset_stub();setup_player(&p);p.feedback=(struct feedback){.owner=&p,.proxy=(struct wp_presentation_feedback *)(uintptr_t)31};
 output_sync(&p.feedback,p.feedback.proxy,p.b.output);presented_frame(&p.feedback,p.feedback.proxy,0,100,0,16666666,0,99,15);
 CHECK(wait_frame(&p)==0 && p.presented==1 && p.last_sequence==99);
 p.feedback=(struct feedback){.owner=&p,.done=1,.presented=1,.sync_outputs=1,.kind=15,.refresh=16666666,.stamp=101000000000ull,.sequence=101};
 CHECK(wait_frame(&p)==0 && p.missed_vblanks==1 && p.presented==2);
 CHECK(wait_frame(&p)==-ESTALE);
 p.feedback.sequence=102;p.feedback.kind=7;CHECK(wait_frame(&p)==-ENOTSUP);
 p.feedback.kind=15;p.feedback.refresh=0;CHECK(wait_frame(&p)==-ENOTSUP);
 p.feedback.refresh=16666666;p.feedback.sync_outputs=2;CHECK(wait_frame(&p)==-ENOTSUP);
 p.b.g=(struct lv_gates){.globals=31,.outputs=1,.width=1920,.height=1080,.refresh=60000,.scale=1,.transform=1,.configured=1,.fullscreen=1,.name_ok=1,.linear_xrgb=1,.clock_seen=1,.clock_id=1,.peer_pid=42,.peer_uid=1000,.seats=1};
 p.b.expected=(struct gp_session){1000,42,1};CHECK(preflight(&p.b)==0);
 p.b.g.clock_id=0;CHECK(preflight(&p.b)==-ENOTSUP);p.b.g.clock_id=(uint32_t)CLOCK_MONOTONIC;
 p.b.g.clock_seen=0;CHECK(preflight(&p.b)==-ENOTSUP);p.b.g.clock_seen=1;
 p.b.g.peer_pid=43;CHECK(preflight(&p.b)==-ENOTSUP);p.b.g.peer_pid=42;
 p.b.g.seats=0;CHECK(preflight(&p.b)==-ENOTSUP);
 {int output[2],saved;char record[512];ssize_t n;
  reset_stub();setup_player(&p);CHECK(!pipe2(output,O_NONBLOCK|O_CLOEXEC));saved=dup(1);CHECK(saved>=3 && dup2(output[1],1)==1);
  p.stage.enabled=1;strcpy(p.stage.run,"app-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");strcpy(p.stage.instance,"bbbbbbbbbbbbbbbb");strcpy(p.stage.epoch,"cccccccccccccccccccccccccccccccc");
  p.stage.held=(struct gp_stage_tag){99,GP_STAGE_RECORDING};p.b.g.clock_seen=1;p.b.g.clock_id=(uint32_t)CLOCK_MONOTONIC;
  p.feedback=(struct feedback){.owner=&p,.done=1,.presented=1,.sync_outputs=1,.kind=15,.refresh=16666666,.stamp=99000000000ull,.sequence=1,.tag={98,GP_STAGE_LISTENING}};
  CHECK(wait_frame(&p)==0);n=read(output[0],record,sizeof(record)-1u);CHECK(n>0);record[n]=0;CHECK(strstr(record,"\"ind_seq\":98") && strstr(record,"mic-listening") && !strstr(record,"mic-recording"));
  p.b.g.clock_id=0;p.feedback.sequence=2;CHECK(wait_frame(&p)==-ENOTSUP);CHECK(read(output[0],record,sizeof(record))<0 && errno==EAGAIN);
  CHECK(dup2(saved,1)==1 && !close(saved) && !close(output[0]) && !close(output[1]));
 }
 {char *text=NULL;size_t size=0;char message[256];FILE *out;
  /* bounded, JSON-escaped gp_media error_message in the final report */
  memset(message,'x',sizeof(message));memcpy(message,"bad \"caps\"\\\n\x01\xc3",14);message[255]=0;
  out=open_memstream(&text,&size);CHECK(out && report_message(out,message,sizeof(message))==0);CHECK(!fclose(out));
  CHECK(!strncmp(text,"\"bad \\\"caps\\\"\\\\\\u000a\\u0001\\u00c3xxx",36));
  CHECK(size==2+32+(GP_REPORT_MESSAGE_MAX-14) && text[size-1]=='"' && text[size-2]=='x');free(text);text=NULL;
  out=open_memstream(&text,&size);CHECK(out && report_message(out,"",1)==0);CHECK(!fclose(out));
  CHECK(size==2 && !strcmp(text,"\"\""));free(text);
 }
 printf("{\"assertions\":%u,\"device_execution\":false,\"Wayland_connection\":false,\"pass\":true}\n",checks);
 return 0;
}
