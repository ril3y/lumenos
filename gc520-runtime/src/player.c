/* SPDX-License-Identifier: MIT */
#define _GNU_SOURCE
#include "lumenos-gc520.h"
#include "policy.h"
#include "media.h"
#include "stage.h"
#include <wayland-client.h>
#include "xdg-shell-client-protocol.h"
#include "presentation-time-client-protocol.h"
#include "linux-dmabuf-client-protocol.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <signal.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
_Static_assert(WL_OUTPUT_TRANSFORM_90==1,"protocol transform");
_Static_assert(WP_PRESENTATION_FEEDBACK_KIND_ZERO_COPY==8,"protocol zero-copy bit");
_Static_assert(WP_PRESENTATION_FEEDBACK_KIND_HW_COMPLETION==4,"protocol hardware completion");
#define LV_XRGB 0x34325258u
struct lv_gates {uint32_t globals,outputs,width,height,refresh,scale,transform,configured,config_width,config_height,fullscreen,name_ok,linear_xrgb,clock_seen,clock_id,peer_pid,peer_uid,seats;
 };
struct lv_lease {int commit_attempted;
 };
struct client {
 struct gp_stage *stage;
 struct lv_gates g,commit_g;
 struct gp_session expected;
 struct lv_lease lease;
 struct wl_display *display;
 struct wl_registry *registry;
 struct wl_compositor *compositor;
 struct wl_output *output;
 struct xdg_wm_base *wm;
 struct zwp_linux_dmabuf_v1 *dmabuf;
 struct wp_presentation *presentation;
 struct wl_surface *surface;
 struct xdg_surface *xdg;
 struct xdg_toplevel *top;
 struct zwp_linux_buffer_params_v1 *params;
 struct wl_buffer *buffer;
 struct wp_presentation_feedback *feedback;
 struct wl_callback *sync;
 uint32_t names[5],pending_width,pending_height,pending_fullscreen;
 uint32_t sync_done,params_done,params_failed,buffer_releases,presented,discarded,sync_outputs,kind,refresh_ns;
 uint64_t timestamp_ns,sequence;
 uint64_t presented_event_ns,release_event_ns,sync_event_ns,detach_request_ns,detach_ack_ns;
 uint64_t role_request_begin_ns,role_request_end_ns,role_ack_ns,final_sync_ack_ns;
 int event_clock_error;
 uint32_t seat_name;
 int detaching;
 int roles_destroyed;
 int fatal,restored_sync,cleanup_error,render_attempted,hold_complete;
};
static int preflight(const struct client *);
static volatile sig_atomic_t stopped;
static void stop_signal(int sig){(void)sig;
 stopped=1;
 }
static int now(uint64_t *out)
{
 struct timespec t;
 *out=0;
 if(clock_gettime(CLOCK_MONOTONIC,&t))return errno?-errno:-EIO;
 if(t.tv_sec<0 || (uint64_t)t.tv_sec>(UINT64_MAX-999999999u)/1000000000u)return -EOVERFLOW;
 *out=(uint64_t)t.tv_sec*1000000000u+(uint64_t)t.tv_nsec;
 return 0;
}
static int deadline(uint64_t *out,uint64_t duration)
{int e=now(out);
 if(e)return e;
 if(*out>UINT64_MAX-duration)return -EOVERFLOW;
 *out+=duration;
 return 0;
 }
static void stamp_event(struct client *p,uint64_t *out)
{int e=now(out);
 if(e){p->event_clock_error=e;
  p->fatal=e;
  }}
/* No blocking roundtrip: every read/flush/poll has an absolute monotonic bound.
 * Cleanup may ignore an output/user-stop gate, never a dead IPC connection. */
static int pump(struct client *p,uint64_t end,const uint32_t *condition,int cleanup)
{
 for(;;){uint64_t stamp=0,delta;
  struct pollfd fd[2];nfds_t nfds=1;
  int e,blocked=0;
  if(wl_display_dispatch_pending(p->display)<0)return -EIO;
  if(!cleanup && (p->fatal || stopped))return p->fatal?p->fatal:-ECANCELED;
  if(condition && *condition)return 0;
  if(!cleanup && p->stage){e=now(&stamp);if(!e)e=gp_stage_poll(p->stage,stamp);
   if(e){if(!p->stage->stopping)p->stage->reason="protocol";p->fatal=e;return e;}}
  e=now(&stamp);
  if(e)return e;
  if(stamp>=end)return condition?-ETIMEDOUT:0;
  if(wl_display_prepare_read(p->display)!=0)continue;
  if(wl_display_flush(p->display)<0){if(errno!=EAGAIN){wl_display_cancel_read(p->display);
    return -EIO;
    }blocked=1;
   }
  delta=(end-stamp+999999u)/1000000u;
  if(delta>1000u)delta=1000u;
  if(!cleanup && p->stage){if(delta>10u)delta=10u;fd[1]=(struct pollfd){STDIN_FILENO,POLLIN,0};nfds=2;}
  fd[0]=(struct pollfd){wl_display_get_fd(p->display),(short)(POLLIN|(blocked?POLLOUT:0)),0};
  e=poll(fd,nfds,(int)delta);
  if(e<0){wl_display_cancel_read(p->display);
   if(errno==EINTR)continue;
   return -errno;
   }
  if(fd[0].revents&(POLLERR|POLLHUP|POLLNVAL)){wl_display_cancel_read(p->display);
   return -EIO;
   }
  if(fd[0].revents&POLLIN){if(wl_display_read_events(p->display)<0)return -EIO;
   }
  else wl_display_cancel_read(p->display);
 }
}
static void sync_done(void *data,struct wl_callback *callback,uint32_t serial)
{struct client *p=data;
 (void)serial;
 stamp_event(p,&p->sync_event_ns);
 p->sync_done=1;
 if(p->sync==callback)p->sync=NULL;
 wl_callback_destroy(callback);
 }
static const struct wl_callback_listener sync_listener={sync_done};
static int synchronize(struct client *p,int cleanup)
{
 uint64_t end;
 int e;
 if(p->sync)return -EPROTO;
 p->sync_done=0;
 p->sync=wl_display_sync(p->display);
 if(!p->sync || wl_callback_add_listener(p->sync,&sync_listener,p))return -ENOMEM;
 e=deadline(&end,2000000000ull);
 if(!e)e=pump(p,end,&p->sync_done,cleanup);
 return e?e:p->event_clock_error;
}
static void ping(void *data,struct xdg_wm_base *wm,uint32_t serial)
{(void)data;
 xdg_wm_base_pong(wm,serial);
 }
static const struct xdg_wm_base_listener wm_listener={ping};
static void geometry(void *data,struct wl_output *output,int32_t x,int32_t y,int32_t pw,int32_t ph,int32_t sub,const char *make,const char *model,int32_t transform)
{struct client *p=data;
 (void)output;
 (void)x;
 (void)y;
 (void)pw;
 (void)ph;
 (void)sub;
 (void)make;
 (void)model;
 if(p->lease.commit_attempted && !p->detaching && (uint32_t)transform!=p->commit_g.transform)p->fatal=-ESTALE;
 p->g.transform=(uint32_t)transform;
 }
static void mode(void *data,struct wl_output *output,uint32_t flags,int32_t width,int32_t height,int32_t refresh)
{struct client *p=data;
 (void)output;
 if(flags&WL_OUTPUT_MODE_CURRENT){if(p->lease.commit_attempted && !p->detaching && ((uint32_t)width!=1920 || (uint32_t)height!=1080 || (uint32_t)refresh!=60000))p->fatal=-ESTALE;
  p->g.width=(uint32_t)width;
  p->g.height=(uint32_t)height;
  p->g.refresh=(uint32_t)refresh;
  }}
static void output_done(void *data,struct wl_output *output){(void)data;
 (void)output;
 }
static void scale(void *data,struct wl_output *output,int32_t value){struct client *p=data;
 (void)output;
 if(p->lease.commit_attempted && !p->detaching && value!=1)p->fatal=-ESTALE;
 p->g.scale=(uint32_t)value;
 }
static void output_name(void *data,struct wl_output *output,const char *name){struct client *p=data;
 (void)output;
 p->g.name_ok=!strcmp(name,"LVDS-1")?1u:0u;
 if(!p->g.name_ok && p->lease.commit_attempted && !p->detaching)p->fatal=-ESTALE;
 }
static void description(void *data,struct wl_output *output,const char *text){(void)data;
 (void)output;
 (void)text;
 }
static const struct wl_output_listener output_listener={geometry,mode,output_done,scale,output_name,description};
static void format(void *data,struct zwp_linux_dmabuf_v1 *object,uint32_t fmt){(void)data;
 (void)object;
 (void)fmt;
 }
static void modifier(void *data,struct zwp_linux_dmabuf_v1 *object,uint32_t fmt,uint32_t hi,uint32_t lo)
{struct client *p=data;
 (void)object;
 if(fmt==LV_XRGB && !hi && !lo)p->g.linear_xrgb=1;
 }
static const struct zwp_linux_dmabuf_v1_listener dmabuf_listener={format,modifier};
static void clock_id(void *data,struct wp_presentation *object,uint32_t id){struct client *p=data;
 (void)object;
 if(p->lease.commit_attempted && !p->detaching && (p->g.clock_seen!=1 || id!=p->g.clock_id))p->fatal=-ESTALE;
 p->g.clock_seen=1;
 p->g.clock_id=id;
 }
static const struct wp_presentation_listener presentation_listener={clock_id};
static void global(void *data,struct wl_registry *registry,uint32_t name,const char *interface,uint32_t version)
{
 struct client *p=data;
 unsigned at;
 uint32_t minimum;
 if(!strcmp(interface,"wl_seat")){if(p->seat_name)p->fatal=-ENOTSUP;
  else {p->seat_name=name;
   p->g.seats=1;
   }return;
  }
 if(!strcmp(interface,"wl_compositor")){at=0;
  minimum=4;
  }
 else if(!strcmp(interface,"wl_output")){at=1;
  minimum=4;
  ++p->g.outputs;
  }
 else if(!strcmp(interface,"xdg_wm_base")){at=2;
  minimum=1;
  }
 else if(!strcmp(interface,"zwp_linux_dmabuf_v1")){at=3;
  minimum=3;
  }
 else if(!strcmp(interface,"wp_presentation")){at=4;
  minimum=1;
  }else return;
 if(version<minimum || p->names[at]){p->fatal=-ENOTSUP;
  return;
  }
 p->names[at]=name;
 switch(at){
 case 0:p->compositor=wl_registry_bind(registry,name,&wl_compositor_interface,minimum);
  if(!p->compositor)p->fatal=-ENOMEM;
  break;
 case 1:p->output=wl_registry_bind(registry,name,&wl_output_interface,minimum);
  if(!p->output || wl_output_add_listener(p->output,&output_listener,p))p->fatal=-ENOMEM;
  break;
 case 2:p->wm=wl_registry_bind(registry,name,&xdg_wm_base_interface,minimum);
  if(!p->wm || xdg_wm_base_add_listener(p->wm,&wm_listener,p))p->fatal=-ENOMEM;
  break;
 case 3:p->dmabuf=wl_registry_bind(registry,name,&zwp_linux_dmabuf_v1_interface,minimum);
  if(!p->dmabuf || zwp_linux_dmabuf_v1_add_listener(p->dmabuf,&dmabuf_listener,p))p->fatal=-ENOMEM;
  break;
 default:p->presentation=wl_registry_bind(registry,name,&wp_presentation_interface,minimum);
  if(!p->presentation || wp_presentation_add_listener(p->presentation,&presentation_listener,p))p->fatal=-ENOMEM;
  break;
 }
 if(!p->fatal)p->g.globals|=1u<<at;
}
static void removed(void *data,struct wl_registry *registry,uint32_t name)
{struct client *p=data;
 (void)registry;
 if(name==p->seat_name){p->g.seats=0;
  p->fatal=-ENODEV;
  }for(unsigned i=0;i<5;++i)if(p->names[i]==name){p->g.globals&=~(1u<<i);
  if(i==1)p->g.outputs=0;
  p->fatal=-ENODEV;
  }}
static const struct wl_registry_listener registry_listener={global,removed};
static void configure(void *data,struct xdg_toplevel *top,int32_t width,int32_t height,struct wl_array *states)
{
 struct client *p=data;
 (void)top;
 p->pending_width=(uint32_t)width;
 p->pending_height=(uint32_t)height;
 p->pending_fullscreen=0;
 if(states->size%sizeof(uint32_t)){p->fatal=-EPROTO;
  return;
  }
 for(size_t at=0;at<states->size;at+=sizeof(uint32_t)){uint32_t state;
  memcpy(&state,(const uint8_t *)states->data+at,sizeof(state));
  if(state==XDG_TOPLEVEL_STATE_FULLSCREEN)p->pending_fullscreen=1;
  }
}
static void close_view(void *data,struct xdg_toplevel *top){struct client *p=data;
 (void)top;
 p->fatal=-ECANCELED;
 }
static const struct xdg_toplevel_listener top_listener={.configure=configure,.close=close_view};
static void surface_configure(void *data,struct xdg_surface *surface,uint32_t serial)
{struct client *p=data;
 xdg_surface_ack_configure(surface,serial);
 p->g.config_width=p->pending_width;
 p->g.config_height=p->pending_height;
 p->g.fullscreen=p->pending_fullscreen;
 p->g.configured=1;
 if(p->lease.commit_attempted && !p->detaching && preflight(p))p->fatal=-ESTALE;
 }
static const struct xdg_surface_listener xdg_listener={surface_configure};
static int connect_parent(struct client *p)
{
 const char *path="/run/user/1000/wayland-lumenos";
 struct sockaddr_un address={.sun_family=AF_UNIX};
 struct stat st;
 struct ucred cred;
 socklen_t size=sizeof(cred);
 int fd;
 if(getuid()!=1000u || geteuid()!=1000u)return -EPERM;
 if(lstat("/run/user/1000",&st) || !S_ISDIR(st.st_mode) || st.st_uid!=1000u || (st.st_mode&(S_IWGRP|S_IWOTH)))return -EPERM;
 if(lstat(path,&st) || !S_ISSOCK(st.st_mode) || st.st_uid!=1000u)return -ENODEV;
 if(strlen(path)>=sizeof(address.sun_path))return -EINVAL;
 memcpy(address.sun_path,path,strlen(path)+1u);
 fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
 if(fd<0)return -errno;
 /* One nonblocking connection attempt. Backlog/in-progress errors decline;
  * there is no retry/reconnect to a possibly different compositor. */
 if(connect(fd,(struct sockaddr *)&address,(socklen_t)sizeof(address)) || getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&cred,&size) ||
    size!=sizeof(cred) || cred.uid!=1000u || cred.pid!=(pid_t)p->expected.pid){(void)close(fd);
  return -ENOTCONN;
  }
 if(gp_peer_generation(&p->expected)){(void)close(fd);
  return -ESTALE;
  }
 p->g.peer_uid=cred.uid;
 p->g.peer_pid=(uint32_t)cred.pid;
 p->display=wl_display_connect_to_fd(fd);
 if(!p->display)return -EIO;
 /* API owns/closes fd even on failure. */
 p->registry=wl_display_get_registry(p->display);
 if(!p->registry || wl_registry_add_listener(p->registry,&registry_listener,p))return -ENOMEM;
 return 0;
}
static int make_role(struct client *p)
{
 p->surface=wl_compositor_create_surface(p->compositor);
 if(!p->surface)return -ENOMEM;
 p->xdg=xdg_wm_base_get_xdg_surface(p->wm,p->surface);
 if(!p->xdg || xdg_surface_add_listener(p->xdg,&xdg_listener,p))return -ENOMEM;
 p->top=xdg_surface_get_toplevel(p->xdg);
 if(!p->top || xdg_toplevel_add_listener(p->top,&top_listener,p))return -ENOMEM;
 xdg_toplevel_set_title(p->top,"LumenOS video");
 xdg_toplevel_set_app_id(p->top,"lumenos-gc520-player");
 xdg_toplevel_set_fullscreen(p->top,p->output);
 wl_surface_commit(p->surface);
 return 0;
}
static int preflight(const struct client *p)
{
 const struct lv_gates *g=&p->g;
 if(g->globals!=31 || g->outputs!=1 || g->width!=1920 || g->height!=1080 || g->refresh!=60000 || g->scale!=1 || g->transform!=1 ||
  g->configured!=1 || g->fullscreen!=1 || !g->name_ok || !g->linear_xrgb || g->clock_seen!=1 || g->clock_id!=(uint32_t)CLOCK_MONOTONIC || g->peer_pid!=p->expected.pid || g->peer_uid!=p->expected.uid || g->seats!=1 ||
  (g->config_width && g->config_width!=1080) || (g->config_height && g->config_height!=1920))return -ENOTSUP;
 return 0;
}
struct player;
struct buffer {struct player *owner;
 struct wl_buffer *proxy;
 uint32_t slot,free;
 uint64_t generation;
 };
struct feedback {struct player *owner;
 struct gp_stage_tag tag;
 struct wp_presentation_feedback *proxy;
 uint32_t done,presented,sync_outputs,kind,refresh;
 uint64_t stamp,sequence;
 };
struct player {struct client b;
 struct gp_stage stage;struct gp_stage_tag tags[2];
 struct gp_media media;
 struct lumenos_gc520_producer producer;
 struct lumenos_gc520 *engine;
 struct buffer buffers[2];
 struct feedback feedback;
 uint32_t creating,params_done,params_failed;
 uint64_t frames,presented,last_sequence,missed_vblanks;
 int has_presentation,roles_done,buffers_destroyed;
 };
static void released(void *user,struct wl_buffer *proxy)
{
 struct buffer *b=user;
 if(b->proxy!=proxy || b->free || !b->generation || lumenos_gc520_release(b->owner->engine,b->slot,b->generation)){b->owner->b.fatal=-EPROTO;
  return;
  }b->free=1;
}
static const struct wl_buffer_listener buffer_listener={released};
static void created(void *user,struct zwp_linux_buffer_params_v1 *params,struct wl_buffer *proxy)
{struct player *p=user;
 struct buffer *b=&p->buffers[p->creating];
 if(b->proxy){p->b.fatal=-EPROTO;
  return;
  }b->proxy=proxy;
 p->params_done=1;
 if(wl_buffer_add_listener(proxy,&buffer_listener,b))p->b.fatal=-ENOMEM;
 if(p->b.params==params)p->b.params=NULL;
 zwp_linux_buffer_params_v1_destroy(params);
 }
static void failed(void *user,struct zwp_linux_buffer_params_v1 *params)
{struct player *p=user;
 p->params_done=p->params_failed=1;
 if(p->b.params==params)p->b.params=NULL;
 zwp_linux_buffer_params_v1_destroy(params);
 }
static const struct zwp_linux_buffer_params_v1_listener params_listener={created,failed};
static void output_sync(void *user,struct wp_presentation_feedback *proxy,struct wl_output *output)
{struct feedback *f=user;
 (void)proxy;
 if(output!=f->owner->b.output)f->owner->b.fatal=-EXDEV;
 else ++f->sync_outputs;
 }
static void presented_frame(void *user,struct wp_presentation_feedback *proxy,uint32_t hi,uint32_t lo,uint32_t ns,uint32_t refresh,uint32_t shi,uint32_t slo,uint32_t kind)
{
 struct feedback *f=user;
 uint64_t sec=((uint64_t)hi<<32)|lo;
 if(f->proxy!=proxy || f->done || ns>=1000000000u || sec>(UINT64_MAX-ns)/1000000000u)f->owner->b.fatal=-EPROTO;
 else {f->stamp=sec*1000000000u+ns;
  f->sequence=((uint64_t)shi<<32)|slo;
  f->kind=kind;
  f->refresh=refresh;
  f->presented=1;
  }
 f->done=1;
 f->proxy=NULL;
 wp_presentation_feedback_destroy(proxy);
}
static void discarded_frame(void *user,struct wp_presentation_feedback *proxy)
{struct feedback *f=user;
 f->done=1;
 f->owner->b.fatal=-EIO;
 f->proxy=NULL;
 wp_presentation_feedback_destroy(proxy);
 }
static const struct wp_presentation_feedback_listener feedback_listener={output_sync,presented_frame,discarded_frame};
static int wait_frame(struct player *p)
{
 struct feedback *f=&p->feedback;
 uint64_t end;
 int e=deadline(&end,2000000000ull);
 if(!e)e=pump(&p->b,end,&f->done,0);
 if(e)return e;
 if(p->stage.enabled && (p->b.g.clock_seen!=1 || p->b.g.clock_id!=(uint32_t)CLOCK_MONOTONIC))return -ENOTSUP;
 if(f->presented!=1 || f->sync_outputs!=1 || f->kind!=15 || f->refresh<16000000 || f->refresh>17000000 || !f->stamp)return -ENOTSUP;
 if(p->has_presentation){uint64_t delta;
  if(f->sequence<=p->last_sequence)return -ESTALE;
  delta=f->sequence-p->last_sequence-1u;
  if(delta>UINT64_MAX-p->missed_vblanks)return -EOVERFLOW;
  p->missed_vblanks+=delta;
  }
 p->last_sequence=f->sequence;
 p->has_presentation=1;
 ++p->presented;
 if(p->stage.enabled){uint64_t stamp;int err=now(&stamp);if(!err)err=gp_stage_progress(&p->stage,f->tag,f->stamp,p->presented,stamp);if(err){p->stage.reason=err==-EPROTO?"presentation":"io";return err;}}
 return 0;
}
static int make_buffers(struct player *p)
{
 for(uint32_t i=0;i<2;++i){struct lumenos_gc520_buffer info;
  uint64_t end;
  int e=lumenos_gc520_buffer(p->engine,i,&info);
  if(e)return e;
  p->buffers[i]=(struct buffer){p,NULL,i,1,0};
  p->creating=i;
  p->params_done=p->params_failed=0;
  p->b.params=zwp_linux_dmabuf_v1_create_params(p->b.dmabuf);
  if(!p->b.params || zwp_linux_buffer_params_v1_add_listener(p->b.params,&params_listener,p))return -ENOMEM;
  zwp_linux_buffer_params_v1_add(p->b.params,info.fd,0,info.offset,info.pitch,0,0);
  zwp_linux_buffer_params_v1_create(p->b.params,(int32_t)info.width,(int32_t)info.height,info.fourcc,0);
  e=deadline(&end,2000000000ull);
  if(!e)e=pump(&p->b,end,&p->params_done,0);
  if(e)return e;
  if(p->params_failed || !p->buffers[i].proxy)return -ENOTSUP;
 }return 0;
}
static int play_step(struct player *p)
{
 uint32_t slot=(uint32_t)(p->frames%2u);
 struct client *b=&p->b;uint64_t end;int e;
  if(p->frames==UINT64_MAX)return -EOVERFLOW;
  if(p->frames){if(p->stage.enabled)p->stage.reason="presentation";e=wait_frame(p);if(e)return e;}
  e=deadline(&end,2000000000ull);
  if(e)return e;
  for(;;){uint64_t stamp,slice;
   if(p->stage.enabled){e=now(&stamp);if(!e)e=gp_stage_poll(&p->stage,stamp);if(e){if(!p->stage.stopping)p->stage.reason="protocol";return e;}p->stage.reason="decode";}
   e=lumenos_gc520_prepare(p->engine,slot);
   if(e!=-EAGAIN)break;
   e=now(&stamp);
   if(e)return e;
   if(stamp>=end)return -ETIMEDOUT;
   slice=end-stamp>1000000u?stamp+1000000u:end;
   e=pump(b,slice,NULL,0);
   if(e)return e;
   }
  if(e==LUMENOS_GC520_EOS){if(!p->frames)return -ENODATA;
   if(p->stage.enabled)p->stage.reason="eos";
   return LUMENOS_GC520_EOS;
   }if(e)return e;
  e=deadline(&end,2000000000ull);
  if(!e)e=pump(b,end,&p->buffers[slot].free,0);
  if(e)return e;
  if(p->stage.enabled){p->tags[slot]=p->stage.held;p->stage.reason="gpu";e=lumenos_gc520_indicator(p->engine,(unsigned)p->tags[slot].state);if(e)return e;}
  e=lumenos_gc520_draw(p->engine,slot);
  if(e)return e;
  if(stopped)return -ECANCELED;
  if(p->stage.enabled){uint64_t stamp;e=now(&stamp);if(!e)e=gp_stage_tick(&p->stage,stamp);if(e)return e;}
 e=preflight(b);
  if(e)return e;
  p->feedback=(struct feedback){.owner=p,.tag=p->tags[slot]};
  p->feedback.proxy=wp_presentation_feedback(b->presentation,b->surface);
  if(!p->feedback.proxy || wp_presentation_feedback_add_listener(p->feedback.proxy,&feedback_listener,&p->feedback))return -ENOMEM;
  e=lumenos_gc520_consume(p->engine,slot,&p->buffers[slot].generation);
  if(e)return e;
  p->buffers[slot].free=0;
  b->lease.commit_attempted=1;
  wl_surface_attach(b->surface,p->buffers[slot].proxy,0,0);
  wl_surface_damage_buffer(b->surface,0,0,1920,1080);
  wl_surface_commit(b->surface);
  if(wl_display_flush(b->display)<0)return errno?-errno:-EIO;
  ++p->frames;
 return 0;
}
static int play(struct player *p)
{
 struct client *b=&p->b;
 struct wl_region *opaque;
 uint64_t end;
 int e=connect_parent(b);
 if(e)return e;
 e=synchronize(b,0);
 if(!e)e=synchronize(b,0);
 if(e)return e;
 if(b->g.globals!=31 || b->g.outputs!=1 || b->g.seats!=1 || !b->compositor || !b->output || !b->wm || !b->dmabuf || !b->presentation)return -ENOTSUP;
 e=make_role(b);
 if(e)return e;
 e=deadline(&end,2000000000ull);
 if(!e)e=pump(b,end,&b->g.configured,0);
 if(e)return e;
 if(stopped)return -ECANCELED;
 e=preflight(b);
 if(e)return e;
 e=lumenos_gc520_setup(p->engine);
 if(e)return e;
 if(p->stage.enabled){p->stage.reason="gpu";e=lumenos_gc520_layers(p->engine,p->stage.overlay,p->stage.overlay?GP_STAGE_APP_BYTES:0,p->stage.atlas,GP_STAGE_ATLAS_BYTES);if(e)return e;}
 e=make_buffers(p);
 if(e)return e;
 opaque=wl_compositor_create_region(b->compositor);
 if(!opaque)return -ENOMEM;
 wl_region_add(opaque,0,0,1080,1920);
 wl_surface_set_opaque_region(b->surface,opaque);
 wl_region_destroy(opaque);
 xdg_surface_set_window_geometry(b->xdg,0,0,1080,1920);
 wl_surface_set_buffer_scale(b->surface,1);
 wl_surface_set_buffer_transform(b->surface,WL_OUTPUT_TRANSFORM_90);
 for(;;){e=play_step(p);if(e==LUMENOS_GC520_EOS)return 0;if(e)return e;}
}
static int detach_player(struct player *p)
{
 struct client *b=&p->b;
 uint64_t end;
 int e;
 b->detaching=1;
 if(b->lease.commit_attempted){wl_surface_attach(b->surface,NULL,0,0);
  wl_surface_commit(b->surface);
  e=synchronize(b,1);
  if(e)return e;
  }
 if(b->top){xdg_toplevel_destroy(b->top);
  b->top=NULL;
  }if(b->xdg){xdg_surface_destroy(b->xdg);
  b->xdg=NULL;
  }if(b->surface){wl_surface_destroy(b->surface);
  b->surface=NULL;
  }
 p->roles_done=1;
 e=synchronize(b,1);
 if(e)return e;
 for(uint32_t i=0;i<2;++i)if(!p->buffers[i].free && p->buffers[i].generation){e=deadline(&end,2000000000ull);
  if(!e)e=pump(b,end,&p->buffers[i].free,1);
  if(e)return e;
  }
 for(unsigned i=0;i<2;++i)if(p->buffers[i].proxy){wl_buffer_destroy(p->buffers[i].proxy);
  p->buffers[i].proxy=NULL;
  }
 p->buffers_destroyed=1;
 e=synchronize(b,1);
 if(!e)b->restored_sync=1;
 return e;
}
/* gp_media's last error as a bounded JSON string: at most GP_REPORT_MESSAGE_MAX input bytes,
 * quote/backslash escaped, every control or non-ASCII byte as \u00XX (always valid JSON/UTF-8). */
#define GP_REPORT_MESSAGE_MAX 200
static int report_message(FILE *out,const char *message,size_t size)
{
 size_t n=strnlen(message,size<GP_REPORT_MESSAGE_MAX?size:GP_REPORT_MESSAGE_MAX);
 int bad=fputc('"',out)==EOF;
 for(size_t i=0;i<n && !bad;++i){unsigned char c=(unsigned char)message[i];
  if(c=='"' || c=='\\')bad=fprintf(out,"\\%c",c)<0;
  else if(c<0x20 || c>=0x7f)bad=fprintf(out,"\\u%04x",c)<0;
  else bad=fputc(c,out)==EOF;
  }
 return bad || fputc('"',out)==EOF?-EIO:0;
}
static int finish_player(struct player *p,int e)
{
 int stage_mode=p->stage.enabled,uncertain,user_stop;
 user_stop=e==-ECANCELED && (stopped || p->b.fatal==-ECANCELED || (stage_mode && p->stage.stopping));
 if(stage_mode && stopped && e==-ECANCELED && !p->stage.stopping)p->stage.reason="stop";
 if(stage_mode){int record_error=user_stop?0:(e<0?e:0);int reported=gp_stage_exit(&p->stage,p->stage.reason,record_error,p->presented);if(reported && !e)e=reported;}
 uncertain=lumenos_gc520_uncertain(p->engine);
 if(!uncertain && p->b.display){int cleanup=detach_player(p);
  if(cleanup){p->b.cleanup_error=cleanup;
   if(!e)e=cleanup;
   }}
 for(unsigned i=0;i<2;++i)if(!p->buffers[i].free && p->buffers[i].generation)uncertain=1;
 if(!uncertain){int cleanup=lumenos_gc520_close(p->engine);
  if(!cleanup)p->engine=NULL;
  else {p->b.cleanup_error=cleanup;
   if(!e)e=cleanup;
   uncertain=1;
   }}
 if(!uncertain && !p->media.finished && !p->media.stop_error){int cleanup=p->producer.finish(p->producer.user,0);
  if(cleanup && !e)e=cleanup;
  }
 if(user_stop && !uncertain && !p->b.cleanup_error && !p->media.stop_error)e=0;
 if(stage_mode && p->stage.output_error)e=-EIO;
 if(!stage_mode){printf("{\"component\":\"lumenos-gc520\",\"version\":\"0.1.0\",\"error\":%d,\"cleanup_error\":%d,\"frames\":%"PRIu64",\"presented\":%"PRIu64",\"missed_vblanks\":%"PRIu64",\"user_stop\":%s,\"uncertain\":%s,\"software_restored\":%s,\"hardware_qualified\":false,\"error_message\":",e,p->b.cleanup_error,p->frames,p->presented,p->missed_vblanks,user_stop?"true":"false",uncertain?"true":"false",p->b.restored_sync?"true":"false");
 (void)report_message(stdout,p->media.error_message,sizeof(p->media.error_message));
 fputs("}\n",stdout);}
 if(uncertain || p->media.stop_error){fputs("GC520 resources retained until process exit; no retry/reset/reuse.\n",stderr);
  return 3;
  }
 if(p->b.display)wl_display_disconnect(p->b.display);
 if(stage_mode){int cleanup=gp_stage_close(&p->stage);if(cleanup && !e)e=cleanup;
  if(!cleanup && p->b.restored_sync && !p->b.cleanup_error){int reported=gp_stage_retired(&p->stage);if(reported && !e)e=reported;}}
 free(p);
 return e?1:0;
}
#ifndef GP_NO_MAIN
int main(int argc,char **argv)
{
 struct gp_session session;
 struct player *p;
 struct sigaction action={0};
 int fd,e,stage_mode=argc>1 && !strcmp(argv[1],"--stage-v1");int fds[4]={-1,-1,-1,-1};
 struct gp_stage initial={.config_fd=-1,.video_fd=-1,.atlas_fd=-1,.overlay_fd=-1};
 if(stage_mode){if(gp_stage_arguments(argc,argv,fds) || gp_stage_stdio())return 2;}
 else if(argc!=3 || strcmp(argv[1],"--file"))return 2;
 e=gp_authorization(&session);
 if(e){fputs("GC520 player is disabled or lacks a current session authorization.\n",stderr);
  return 2;
  }
 if(stage_mode){uint64_t stamp;e=now(&stamp);if(!e)e=gp_stage_open(&initial,fds,stamp);
  if(e){(void)gp_stage_close(&initial);return 2;}
  fd=fcntl(initial.video_fd,F_DUPFD_CLOEXEC,3);
 }else fd=gp_open_input(argv[2]);
 if(fd<0){fputs("GC520 input must be a bounded regular local file.\n",stderr);
  if(stage_mode)(void)gp_stage_close(&initial);
  return 2;
  }
 p=calloc(1,sizeof(*p));
 if(!p){(void)close(fd);
  if(stage_mode)(void)gp_stage_close(&initial);
  return 2;
  }p->b.expected=session;
 if(stage_mode){p->stage=initial;p->stage.reason="presentation";p->b.stage=&p->stage;}
 gp_media_init(&p->media,fd,&p->producer);
 p->engine=stage_mode?lumenos_gc520_new_stage(&p->producer):lumenos_gc520_new(&p->producer);
 if(!p->engine){(void)p->producer.finish(p->producer.user,0);
  if(stage_mode)(void)gp_stage_close(&p->stage);
  free(p);
  return 2;
  }
 action.sa_handler=stop_signal;
 sigemptyset(&action.sa_mask);
 if(sigaction(SIGTERM,&action,NULL) || sigaction(SIGINT,&action,NULL))return 2;
 action.sa_handler=SIG_IGN;
 if(sigaction(SIGPIPE,&action,NULL))return 2;
 return finish_player(p,play(p));
}
#endif
