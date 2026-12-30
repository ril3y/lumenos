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
static int command_writer=-1,present_event,slow_prepare,mutate_draw,close_error,uncertain_stub,observe_cleanup,output_reader=-1;
static unsigned engine_closed,disconnected,draw_calls,indicator_calls,fail_sync_at;static const char *expected_reason;static int expected_error;static int observed_fds[4];
static struct client *teardown;static struct player *stream;
static unsigned pending_sync,sync_count,event_count,events[128],surface_gone,release_sent,fail_role_wait,early_release;
const struct wl_interface wl_callback_interface={"mock_callback",1,0,NULL,0,NULL};
const struct wl_interface wl_output_interface={"wl_output_interface",1,0,NULL,0,NULL};
const struct wl_interface wl_compositor_interface={"wl_compositor_interface",1,0,NULL,0,NULL};
const struct wl_interface xdg_wm_base_interface={"xdg_wm_base_interface",1,0,NULL,0,NULL};
const struct wl_interface zwp_linux_dmabuf_v1_interface={"zwp_linux_dmabuf_v1_interface",1,0,NULL,0,NULL};
const struct wl_interface wp_presentation_feedback_interface={"wp_presentation_feedback_interface",1,0,NULL,0,NULL};
const struct wl_interface wp_presentation_interface={"wp_presentation_interface",1,0,NULL,0,NULL};

static void event(unsigned value){if(event_count>=128)abort();events[event_count++]=value;}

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
  if(pending_sync){if(sync_count+1u==fail_sync_at)return -1;pending_sync=0;++sync_count;event(20u+sync_count);sync_done(teardown,(struct wl_callback *)(uintptr_t)22,0);}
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
int wl_display_read_events(struct wl_display *d){(void)d;++read_calls;ready=1;if(present_event && stream){present_event=0;output_sync(&stream->feedback,stream->feedback.proxy,stream->b.output);presented_frame(&stream->feedback,stream->feedback.proxy,0,100,0,16666666,0,1,15);}return read_error?-1:0;}
static int fake_poll(struct pollfd *fds,nfds_t count,int timeout)
{(void)timeout;++poll_calls;if((count!=1 && count!=2) || fds[0].fd!=91)abort();requested_events=fds[0].events;
 if(command_writer>=0){char raw[512];int n=snprintf(raw,sizeof(raw),"{\"t\":\"overlay\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\",\"ind_seq\":8,\"state\":\"mic-recording\"}\n",stream->stage.run,stream->stage.instance,stream->stage.epoch);CHECK(count==2 && n>0 && write(command_writer,raw,(size_t)n)==n);command_writer=-1;fds[0].revents=0;fds[1].revents=POLLIN;return 1;}
 if(interrupt_once){interrupt_once=0;errno=EINTR;return -1;}fds[0].revents=POLLIN;return 1;}
uint32_t wl_proxy_get_version(struct wl_proxy *p){(void)p;return 1;}
void wl_proxy_destroy(struct wl_proxy *p){(void)p;}
int wl_proxy_add_listener(struct wl_proxy *p,void (**implementation)(void),void *data)
{(void)implementation;(void)data;if(p==(struct wl_proxy *)(uintptr_t)31)return 0;if(teardown && p==(struct wl_proxy *)(uintptr_t)22){pending_sync=1;return 0;}return -1;}

struct wl_proxy *wl_proxy_marshal_flags(struct wl_proxy *proxy,uint32_t opcode,const struct wl_interface *interface,uint32_t version,uint32_t flags,...)
{
 (void)interface;(void)version;(void)flags;
 if(!teardown)return NULL;
 if(proxy==(struct wl_proxy *)(uintptr_t)25)return (struct wl_proxy *)(uintptr_t)31;
 if(proxy==(struct wl_proxy *)teardown->display){CHECK(opcode==WL_DISPLAY_SYNC);event(10u+sync_count);return (struct wl_proxy *)(uintptr_t)22;}
 if(proxy==(struct wl_proxy *)(uintptr_t)11){
  if(opcode==WL_SURFACE_ATTACH)event(1);
  else if(opcode==WL_SURFACE_COMMIT)event(2);
  else if(opcode==WL_SURFACE_DAMAGE_BUFFER){}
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
{clock_calls=fail_clock_at=0;dispatch_error=read_error=flush_block=interrupt_once=0;ready=0;stopped=0;dispatch_calls=prepare_calls=cancel_calls=flush_calls=read_calls=poll_calls=0;requested_events=0;teardown=NULL;stream=NULL;pending_sync=sync_count=event_count=surface_gone=release_sent=fail_role_wait=early_release=0;command_writer=-1;present_event=slow_prepare=mutate_draw=close_error=uncertain_stub=observe_cleanup=0;engine_closed=disconnected=draw_calls=indicator_calls=fail_sync_at=0;output_reader=-1;}

int lumenos_gc520_release(struct lumenos_gc520 *c,uint32_t slot,uint64_t generation)
{(void)c;CHECK(slot<2 && generation==slot+1u);return 0;}
static void setup_player(struct player *p)
{
 *p=(struct player){0};stream=p;teardown=&p->b;
 p->b.display=(struct wl_display *)(uintptr_t)15;p->b.surface=(struct wl_surface *)(uintptr_t)11;
 p->b.top=(struct xdg_toplevel *)(uintptr_t)12;p->b.xdg=(struct xdg_surface *)(uintptr_t)13;p->b.lease.commit_attempted=1;
 for(unsigned i=0;i<2;++i)p->buffers[i]=(struct buffer){p,(struct wl_buffer *)(uintptr_t)(14u+10u*i),i,0,i+1u};
}
static void gates(struct player *p)
{
 p->b.g=(struct lv_gates){.globals=31,.outputs=1,.width=1920,.height=1080,.refresh=60000,.scale=1,.transform=1,.configured=1,.fullscreen=1,.name_ok=1,.linear_xrgb=1,.clock_seen=1,.clock_id=(uint32_t)CLOCK_MONOTONIC,.peer_pid=42,.peer_uid=1000,.seats=1};
 p->b.expected=(struct gp_session){1000,42,1};p->b.presentation=(struct wp_presentation *)(uintptr_t)25;
}
static void stage(struct player *p)
{
 p->stage.enabled=1;p->stage.config_fd=p->stage.video_fd=p->stage.atlas_fd=p->stage.overlay_fd=-1;
 strcpy(p->stage.run,"app-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");strcpy(p->stage.instance,"bbbbbbbbbbbbbbbb");strcpy(p->stage.epoch,"cccccccccccccccccccccccccccccccc");
 p->stage.held=(struct gp_stage_tag){7,GP_STAGE_LISTENING};p->stage.first_deadline=102000000000ull;p->stage.deadline=200000000000ull;
 p->b.stage=&p->stage;gates(p);
}
int lumenos_gc520_prepare(struct lumenos_gc520 *c,uint32_t slot)
{(void)c;CHECK(slot<2);if(slow_prepare){CHECK(stream->stage.last_presented==1);clock_calls+=3000u;}return 0;}
int lumenos_gc520_indicator(struct lumenos_gc520 *c,unsigned glyph)
{(void)c;++indicator_calls;CHECK(indicator_calls==draw_calls+1u && glyph==(unsigned)stream->tags[stream->frames%2u].state);return 0;}
int lumenos_gc520_draw(struct lumenos_gc520 *c,uint32_t slot)
{(void)c;CHECK(indicator_calls==draw_calls+1u);++draw_calls;CHECK(slot<2 && stream->tags[slot].seq==7);if(mutate_draw)stream->stage.held=(struct gp_stage_tag){8,GP_STAGE_RECORDING};return 0;}
int lumenos_gc520_consume(struct lumenos_gc520 *c,uint32_t slot,uint64_t *generation)
{(void)c;CHECK(slot<2);*generation=slot+1u;return 0;}
int lumenos_gc520_uncertain(const struct lumenos_gc520 *c){(void)c;return uncertain_stub;}
static void no_retired(int consume_exit)
{
 char record[1024];ssize_t n=read(output_reader,record,sizeof(record)-1u);
 if(consume_exit){CHECK(n>0);record[n]=0;CHECK(strstr(record,"\"t\":\"exit\"") && !strstr(record,"retired"));if(expected_reason){char want[96];CHECK(snprintf(want,sizeof(want),"\"reason\":\"%s\",\"error\":%d",expected_reason,expected_error)>0 && strstr(record,want));}}
 else CHECK(n<0 && errno==EAGAIN);
}
int lumenos_gc520_close(struct lumenos_gc520 *c)
{(void)c;if(observe_cleanup){CHECK(!engine_closed && !disconnected);for(unsigned i=0;i<4;++i)CHECK(fcntl(observed_fds[i],F_GETFD)>=0);no_retired(1);}++engine_closed;return close_error;}
void wl_display_disconnect(struct wl_display *d)
{(void)d;if(observe_cleanup){CHECK(engine_closed && !disconnected);for(unsigned i=0;i<4;++i)CHECK(fcntl(observed_fds[i],F_GETFD)>=0);no_retired(0);}++disconnected;}
int __wrap_gp_stage_retired(struct gp_stage *s);
int __real_gp_stage_retired(struct gp_stage *s);
int __wrap_gp_stage_retired(struct gp_stage *s)
{
 if(observe_cleanup){CHECK(engine_closed && disconnected && stream->b.restored_sync && !stream->b.cleanup_error);
  for(unsigned i=0;i<4;++i)CHECK(fcntl(observed_fds[i],F_GETFD)<0 && errno==EBADF);
 }
 return __real_gp_stage_retired(s);
}
static void pipes(int input[2],int output[2],int saved[2])
{CHECK(!pipe2(input,O_NONBLOCK|O_CLOEXEC) && !pipe2(output,O_NONBLOCK|O_CLOEXEC));for(int i=0;i<2;++i){saved[i]=dup(i);CHECK(saved[i]>=3);}CHECK(dup2(input[0],0)==0 && dup2(output[1],1)==1);}
static void unpipes(int input[2],int output[2],int saved[2])
{for(int i=0;i<2;++i){CHECK(dup2(saved[i],i)==i);CHECK(!close(saved[i]) && !close(input[i]) && !close(output[i]));}}
static void play_tests(void)
{
 struct player p;int input[2],output[2],saved[2];char raw[1024];ssize_t n;
 reset_stub();setup_player(&p);stage(&p);pipes(input,output,saved);p.buffers[0].free=1;mutate_draw=1;
 CHECK(!play_step(&p) && draw_calls==1 && indicator_calls==1 && p.frames==1 && p.stage.held.seq==8 && p.feedback.tag.seq==7 && p.feedback.tag.state==GP_STAGE_LISTENING);unpipes(input,output,saved);
 /* New commands while waiting cannot relabel an already drawn buffer. */
 reset_stub();setup_player(&p);stage(&p);pipes(input,output,saved);command_writer=input[1];present_event=1;
 p.feedback=(struct feedback){.owner=&p,.proxy=(struct wp_presentation_feedback *)(uintptr_t)31,.tag={7,GP_STAGE_LISTENING}};
 CHECK(!wait_frame(&p) && p.stage.held.seq==8 && p.stage.held.state==GP_STAGE_RECORDING);
 n=read(output[0],raw,sizeof(raw)-1u);CHECK(n>0);raw[n]=0;CHECK(strstr(raw,"\"ind_seq\":7") && strstr(raw,"mic-listening") && !strstr(raw,"mic-recording"));unpipes(input,output,saved);
 /* A three-second decode cannot withhold an already available first proof. */
 reset_stub();setup_player(&p);stage(&p);pipes(input,output,saved);p.frames=1;p.buffers[1].free=1;slow_prepare=1;
 p.feedback=(struct feedback){.owner=&p,.done=1,.presented=1,.sync_outputs=1,.kind=15,.refresh=16666666,.stamp=100000000000ull,.sequence=1,.tag={7,GP_STAGE_LISTENING}};
 CHECK(!play_step(&p) && p.presented==1 && p.frames==2 && p.stage.last_presented==1 && clock_calls>=3000u);
 n=read(output[0],raw,sizeof(raw)-1u);CHECK(n>0);raw[n]=0;CHECK(strstr(raw,"\"t\":\"progress\""));unpipes(input,output,saved);
}
static void already_delivered_feedback_precedes_startup_timeout(void)
{
 struct player p;int input[2],output[2],saved[2];char raw[1024];ssize_t n;
 reset_stub();setup_player(&p);stage(&p);pipes(input,output,saved);
 // The callback's real presentation timestamp precedes the startup deadline,
 // while dispatch/processing happens just after it. Available proof wins over
 // a timer check; a missing callback still fails via the existing tests.
 p.stage.first_deadline=100000000000ull;
 p.feedback=(struct feedback){.owner=&p,.done=1,.presented=1,.sync_outputs=1,.kind=15,.refresh=16666666,.stamp=99999000000ull,.sequence=1,.tag={7,GP_STAGE_LISTENING}};
 CHECK(!wait_frame(&p) && p.stage.last_presented==1 && !p.stage.stopping);
 n=read(output[0],raw,sizeof(raw)-1u);CHECK(n>0);raw[n]=0;CHECK(strstr(raw,"\"t\":\"progress\""));unpipes(input,output,saved);
}
static void finish_tests(void)
{
 /* The production terminal function is called directly: exit must precede
  * cleanup, retired must follow GPU close, display disconnect and fd close. */
 for(unsigned mode=0;mode<8;++mode){struct player *p;int input[2],output[2],saved[2],e=0,expected=0;char raw[1024];ssize_t n;
  reset_stub();p=calloc(1,sizeof(*p));CHECK(p);setup_player(p);stage(p);p->b.stage=NULL;p->stage.reason="eos";p->media.finished=1;pipes(input,output,saved);
  for(unsigned i=0;i<4;++i){observed_fds[i]=dup(input[0]);CHECK(observed_fds[i]>=3);}p->stage.config_fd=observed_fds[0];p->stage.video_fd=observed_fds[1];p->stage.atlas_fd=observed_fds[2];p->stage.overlay_fd=observed_fds[3];output_reader=output[0];observe_cleanup=1;
  if(mode==1 || mode==2){struct sigaction action={0},old;action.sa_handler=stop_signal;sigemptyset(&action.sa_mask);CHECK(!sigaction(SIGTERM,&action,&old) && !raise(SIGTERM) && !sigaction(SIGTERM,&old,NULL));e=-ECANCELED;p->stage.reason="presentation";}
  if(mode==2){p->stage.stopping=1;p->stage.reason="deadline";}
  if(mode==3){p->stage.reason="protocol";e=-EPROTO;stopped=1;expected=1;}
  expected_reason=mode==1?"stop":mode==2?"deadline":mode==3?"protocol":"eos";expected_error=mode==3?-EPROTO:0;
  if(mode==4){close_error=-EIO;expected=3;}
  if(mode==5){uncertain_stub=1;observe_cleanup=0;expected=3;}
  if(mode==6){fail_sync_at=3;expected=1;}  // final restore sync, after all buffer releases
  if(mode==7){fail_sync_at=1;expected=1;p->buffers[0].free=p->buffers[1].free=1;}  // detach failure without GPU uncertainty
  CHECK(finish_player(p,e)==expected);
  n=read(output[0],raw,sizeof(raw)-1u);
  if(expected!=3){CHECK(engine_closed==1 && disconnected==1);if(mode<6){CHECK(n>0);raw[n]=0;CHECK(strstr(raw,"\"t\":\"retired\"") && !strstr(raw,"error"));}else CHECK(n<0 && errno==EAGAIN);for(unsigned i=0;i<4;++i)CHECK(fcntl(observed_fds[i],F_GETFD)<0 && errno==EBADF);}
  else {if(mode==5){CHECK(n>0);raw[n]=0;CHECK(strstr(raw,"\"t\":\"exit\"") && !strstr(raw,"retired"));}else CHECK(n<0 && errno==EAGAIN);CHECK(!disconnected);for(unsigned i=0;i<4;++i){CHECK(fcntl(observed_fds[i],F_GETFD)>=0);CHECK(!close(observed_fds[i]));}free(p);}
  unpipes(input,output,saved);
 }
}
int main(void)
{
 struct player p;unsigned clocks;
 play_tests();already_delivered_feedback_precedes_startup_timeout();finish_tests();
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
