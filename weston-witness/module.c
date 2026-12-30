/* SPDX-License-Identifier: MIT
 * PRIVATE source-pinned Weston14 prototype. Not staged or enabled. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <inttypes.h>
#include <poll.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <libweston/libweston.h>
#include <libweston/plugin-registry.h>
#include "libweston/libweston-internal.h"
#include "witness-abi.h"
#ifndef SO_PEERPIDFD
#define SO_PEERPIDFD 77
#endif
#define CLIENT_CACHE 32u
#define SURFACE_CACHE 128u
#define OUTPUT_CACHE 32u
#define ENDPOINT "/run/lumenos-weston-witness.sock"
struct witness;
struct cached_client {
 struct witness *w; struct wl_client *client; struct wl_listener destroy;
 struct wl_event_source *event; struct lww_identity id; int pidfd; bool alive;
};
struct cached_surface { struct weston_surface *surface; struct wl_listener destroy, map, unmap, commit; struct cached_client *client; uint64_t commits, buffers; };
struct cached_output { struct weston_output *output; uint64_t generation; };
struct witness {
 struct weston_compositor *compositor;
 struct wl_listener client_create, surface_create, output_create, output_destroy, heads_changed, destroy;
 struct wl_event_source *retry;
 struct cached_client client[CLIENT_CACHE]; struct cached_surface surface[SURFACE_CACHE];
 struct cached_output output[OUTPUT_CACHE];
 uint64_t client_serial, output_serial, scene_serial, connection, scene_generation;
 uint8_t instance[16], boot[16]; struct lww_identity identity; int socket; bool uncertain;
};
static struct witness *singleton;
static uint64_t mono(void) { struct timespec t; if (clock_gettime(CLOCK_MONOTONIC,&t)) return 0; return (uint64_t)t.tv_sec*1000000000u+t.tv_nsec; }
static bool read_starttime(pid_t pid,uint64_t *value)
{
 char path[64],raw[4097],*p,*end; ssize_t n; unsigned int field; int fd;
 snprintf(path,sizeof path,"/proc/%d/stat",(int)pid);
 fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW); if(fd<0)return false;
 n=read(fd,raw,sizeof raw-1); close(fd);
 if(n<=0||n==(ssize_t)sizeof raw-1)return false;
 raw[n]=0; p=strrchr(raw,')'); if(!p||p[1]!=' ')return false; p+=2;
 for(field=3;field<22;field++){p=strchr(p,' ');if(!p)return false;p++;}
 errno=0;*value=strtoull(p,&end,10);
 return !errno&&*value>0&&end>p&&(*end==' '||*end=='\n');
}
static bool pidfd_live(int fd){struct pollfd p={.fd=fd,.events=POLLIN};return poll(&p,1,0)==0;}
static bool boot_id(uint8_t value[16])
{
 char raw[38];unsigned int i,n=0,b;ssize_t bytes;
 int fd=open("/proc/sys/kernel/random/boot_id",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);if(fd<0)return false;
 bytes=read(fd,raw,sizeof raw);close(fd);if(bytes!=37||raw[36]!='\n')return false;
 for(i=0;i<36;){if(i==8||i==13||i==18||i==23){if(raw[i++]!='-')return false;continue;}
 if(sscanf(raw+i,"%2x",&b)!=1||n>=16)return false;
 value[n++]=(uint8_t)b;i+=2;}return n==16;
}
static void disconnect_witness(struct witness *w){if(w->socket>=0)close(w->socket);w->socket=-1;}
static void hex16(char out[33],const uint8_t value[16]){unsigned int i;for(i=0;i<16;i++)snprintf(out+2*i,3,"%02x",value[i]);}
static bool emit(struct witness *w,const char *raw,size_t size)
{
 ssize_t n;if(w->socket<0)return false;if(!size||size>LWW_PACKET){disconnect_witness(w);return false;}
 n=send(w->socket,raw,size,MSG_DONTWAIT|MSG_NOSIGNAL);
 if(n==(ssize_t)size)return true;
 disconnect_witness(w);return false; /* Loss/overflow never queues stale proof. */
}
static void invalidate(struct witness *w,uint64_t serial,const char *reason)
{
 char raw[384],instance[33];int n;hex16(instance,w->instance);
 n=snprintf(raw,sizeof raw,"{\"abi\":2,\"type\":\"unavailable\",\"instance\":\"%s\",\"connection\":%"PRIu64",\"serial\":%"PRIu64",\"reason\":\"%s\"}",instance,w->connection,serial,reason);
 if(n>0&&(size_t)n<sizeof raw)emit(w,raw,(size_t)n);else disconnect_witness(w);
}
static void changed(struct witness *w)
{if(w->scene_generation==UINT64_MAX)w->uncertain=true;else w->scene_generation++;invalidate(w,0,"scene-lifecycle-changed");}
static struct cached_client *client_find(struct witness *w,struct wl_client *client)
{size_t i;for(i=0;i<CLIENT_CACHE;i++)if(w->client[i].client==client)return &w->client[i];return NULL;}
static void remove_surface(struct cached_surface *s){changed(s->client->w);wl_list_remove(&s->destroy.link);wl_list_remove(&s->map.link);wl_list_remove(&s->unmap.link);wl_list_remove(&s->commit.link);memset(s,0,sizeof *s);}
static void surface_destroy(struct wl_listener *listener,void *data)
{struct cached_surface *s=wl_container_of(listener,s,destroy);(void)data;remove_surface(s);}
static void surface_map(struct wl_listener *listener,void *data)
{struct cached_surface *s=wl_container_of(listener,s,map);(void)data;changed(s->client->w);}
static void surface_unmap(struct wl_listener *listener,void *data)
{struct cached_surface *s=wl_container_of(listener,s,unmap);(void)data;changed(s->client->w);}
static void surface_commit(struct wl_listener *listener,void *data)
{
 struct cached_surface *s=wl_container_of(listener,s,commit);struct weston_surface *surface=data;
 if(surface!=s->surface||surface->witness_commit_overflow||
    surface->witness_commit_count<=s->commits||surface->witness_buffer_commit_count<s->buffers||
    surface->witness_buffer_commit_count>surface->witness_commit_count){s->client->w->uncertain=true;invalidate(s->client->w,0,"commit-counter-unavailable");return;}
 s->commits=surface->witness_commit_count;s->buffers=surface->witness_buffer_commit_count;
 /* Content changes do not invalidate the frozen prior submission's scene.
  * Its immutable commit counters/MSC must be joined by a future consumer. */
}
static int peer_exit(int fd,uint32_t mask,void *data)
{struct cached_client *c=data;(void)fd;(void)mask;c->alive=false;changed(c->w);if(c->event){wl_event_source_remove(c->event);c->event=NULL;}invalidate(c->w,0,"client-exited");return 0;}
static void client_destroy(struct wl_listener *listener,void *data)
{
 struct cached_client *c=wl_container_of(listener,c,destroy);size_t i;(void)data;
 changed(c->w);invalidate(c->w,0,"client-destroyed");
 for(i=0;i<SURFACE_CACHE;i++)if(c->w->surface[i].surface&&c->w->surface[i].client==c)remove_surface(&c->w->surface[i]);
 wl_list_remove(&c->destroy.link);if(c->event)wl_event_source_remove(c->event);if(c->pidfd>=0)close(c->pidfd);memset(c,0,sizeof *c);
}
static struct cached_client *add_client(struct witness *w,struct wl_client *client)
{
 struct cached_client *c=client_find(w,client);socklen_t length=sizeof(int);pid_t pid;uid_t uid;gid_t gid;size_t i;
 if(c)return c;
 for(i=0;i<CLIENT_CACHE;i++)if(!w->client[i].client)break;
 if(i==CLIENT_CACHE||w->client_serial==UINT64_MAX){w->uncertain=true;return NULL;}
 c=&w->client[i];c->w=w;c->client=client;c->pidfd=-1;wl_client_get_credentials(client,&pid,&uid,&gid);
 /* Socket-bound pidfd, never a possibly recycled numeric pidfd_open(pid). */
 if(pid<=0||getsockopt(wl_client_get_fd(client),SOL_SOCKET,SO_PEERPIDFD,&c->pidfd,&length)||length!=sizeof(int)||!pidfd_live(c->pidfd)||!read_starttime(pid,&c->id.starttime)||!pidfd_live(c->pidfd))goto bad;
 if(fcntl(c->pidfd,F_SETFD,FD_CLOEXEC)<0)goto bad;
 c->id.client=++w->client_serial;c->id.pid=(uint32_t)pid;c->id.uid=uid;c->id.gid=gid;c->alive=true;
 c->event=wl_event_loop_add_fd(wl_display_get_event_loop(w->compositor->wl_display),c->pidfd,WL_EVENT_READABLE,peer_exit,c);
 if(!c->event)goto bad;
 c->destroy.notify=client_destroy;wl_client_add_destroy_listener(client,&c->destroy);changed(w);return c;
 bad:if(c->pidfd>=0)close(c->pidfd);memset(c,0,sizeof *c);w->uncertain=true;return NULL;
}
static void client_create(struct wl_listener *listener,void *data)
{struct witness *w=wl_container_of(listener,w,client_create);add_client(w,data);}
static void add_surface(struct witness *w,struct weston_surface *surface)
{
 struct cached_client *c;size_t i;if(!surface->resource)return;
 c=add_client(w,wl_resource_get_client(surface->resource));if(!c)return;
 for(i=0;i<SURFACE_CACHE;i++)if(w->surface[i].surface==surface)return;
 for(i=0;i<SURFACE_CACHE;i++)if(!w->surface[i].surface)break;
 if(i==SURFACE_CACHE){w->uncertain=true;return;}
 if(surface->witness_commit_overflow){w->uncertain=true;return;}
 w->surface[i].surface=surface;w->surface[i].client=c;w->surface[i].commits=surface->witness_commit_count;w->surface[i].buffers=surface->witness_buffer_commit_count;w->surface[i].destroy.notify=surface_destroy;wl_signal_add(&surface->destroy_signal,&w->surface[i].destroy);
 w->surface[i].map.notify=surface_map;wl_signal_add(&surface->map_signal,&w->surface[i].map);
 w->surface[i].unmap.notify=surface_unmap;wl_signal_add(&surface->unmap_signal,&w->surface[i].unmap);
 w->surface[i].commit.notify=surface_commit;wl_signal_add(&surface->commit_signal,&w->surface[i].commit);changed(w);
}
static void surface_create(struct wl_listener *listener,void *data)
{struct witness *w=wl_container_of(listener,w,surface_create);add_surface(w,data);}
static struct cached_output *output_find(struct witness *w,struct weston_output *output)
{size_t i;for(i=0;i<OUTPUT_CACHE;i++)if(w->output[i].output==output)return &w->output[i];return NULL;}
static void add_output(struct witness *w,struct weston_output *output)
{
 size_t i;if(output_find(w,output))return;for(i=0;i<OUTPUT_CACHE;i++)if(!w->output[i].output)break;
 if(i==OUTPUT_CACHE||w->output_serial==UINT64_MAX){w->uncertain=true;return;}
 w->output[i].output=output;w->output[i].generation=++w->output_serial;
}
static void output_create(struct wl_listener *listener,void *data)
{struct witness *w=wl_container_of(listener,w,output_create);add_output(w,data);}
static void output_destroy(struct wl_listener *listener,void *data)
{struct witness *w=wl_container_of(listener,w,output_destroy);struct cached_output *o=output_find(w,data);if(o)memset(o,0,sizeof *o);invalidate(w,0,"output-destroyed");}
static bool output_name_safe(const char *name)
{
 size_t i;if(!name||!name[0])return false;
 for(i=0;i<32&&name[i];i++)if(!((name[i]>='A'&&name[i]<='Z')||(name[i]>='a'&&name[i]<='z')||(name[i]>='0'&&name[i]<='9')||strchr("_.:-",name[i])))return false;
 return i<32;
}
static void heads_changed(struct wl_listener *listener,void *data)
{struct witness *w=wl_container_of(listener,w,heads_changed);(void)data;changed(w);}
static void capture(struct weston_compositor *compositor,struct weston_output *output,struct lww_scene *s,uint32_t render_path)
{
 struct witness *w=singleton;struct cached_output *o;struct weston_paint_node *node;size_t i,j;bool seen;
 memset(s,0,sizeof *s);
 if(!w||w->compositor!=compositor||w->uncertain||w->socket<0||compositor->presentation_clock!=CLOCK_MONOTONIC||!compositor->session_active||!output->enabled)return;
 o=output_find(w,output);
 if(render_path<LWW_RENDERED||render_path>LWW_DIRECT_SCANOUT)goto unavailable;
 s->render_path=render_path;
 if(!o||output->width<=0||output->height<=0||!output_name_safe(output->name)||w->scene_serial==UINT64_MAX)goto unavailable;
 s->abi=LWW_ABI;s->output=output->id;s->output_width=output->width;s->output_height=output->height;s->output_generation=o->generation;s->serial=++w->scene_serial;s->connection=w->connection;s->scene_generation=w->scene_generation;s->capture_ns=mono();
 memcpy(s->instance,w->instance,16);memcpy(s->boot,w->boot,16);s->compositor=w->identity;memcpy(s->output_name,output->name,strlen(output->name));
 /* Include mapped clients even when occluded/pruned/off this output. */
 for(i=0;i<SURFACE_CACHE;i++){
  struct cached_surface *entry=&w->surface[i];
  if(!entry->surface||!weston_surface_is_mapped(entry->surface))continue;
  if(!entry->client->alive)goto unavailable;
  seen=false;for(j=0;j<s->clients;j++)if(s->mapped[j].client==entry->client->id.client)seen=true;
  if(!seen){if(s->clients==LWW_CLIENTS)goto unavailable;s->mapped[s->clients++]=entry->client->id;}
 }
 wl_list_for_each(node,&output->paint_node_z_order_list,z_order_link){
  struct cached_client *c=NULL;struct lww_view *v;pixman_box32_t *box;
  if(s->views==LWW_VIEWS)goto unavailable;
  v=&s->view[s->views++];
  v->n_rects=(uint32_t)pixman_region32_n_rects(&node->visible);
  if(pixman_region32_not_empty(&node->visible))v->flags|=1;
  if(pixman_region32_not_empty(&output->region)&&pixman_region32_equal(&node->visible,&output->region))v->flags|=8;
  box=pixman_region32_extents(&node->visible);v->x1=box->x1;v->y1=box->y1;v->x2=box->x2;v->y2=box->y2;
  if(node->surface->resource){
   c=client_find(w,wl_resource_get_client(node->surface->resource));if(!c||!c->alive)goto unavailable;
   v->client=c->id.client;v->surface=wl_resource_get_id(node->surface->resource);
   for(i=0;i<SURFACE_CACHE;i++)if(w->surface[i].surface==node->surface)break;
   if(i==SURFACE_CACHE||node->surface->witness_commit_overflow)goto unavailable;
   v->commit_count=w->surface[i].commits;v->buffer_commit_count=w->surface[i].buffers;
  }else v->flags|=node->draw_solid?2u:4u;
 }
 if(!s->views||!s->capture_ns)goto unavailable;
 s->valid=1;return;
 unavailable:s->valid=0;invalidate(w,s->serial,"scene-unavailable");
}
static void cancel(struct weston_compositor *compositor,const struct lww_scene *s,const char *reason)
{struct witness *w=singleton;(void)reason;if(w&&w->compositor==compositor&&s->serial&&!s->finished)invalidate(w,s->serial,"commit-not-presented");}
struct message{char data[LWW_PACKET];size_t used;bool good;};
static void append(struct message *m,const char *format,...)
{
 va_list args;int n;if(!m->good)return;va_start(args,format);n=vsnprintf(m->data+m->used,sizeof m->data-m->used,format,args);va_end(args);
 if(n<0||(size_t)n>=sizeof m->data-m->used){m->good=false;return;}m->used+=(size_t)n;
}
static void presented(struct weston_compositor *compositor,struct weston_output *output,const struct lww_scene *s,const struct lww_event *e)
{
 struct witness *w=singleton;struct cached_output *o;struct message m={.good=true};size_t i,j;bool alive;char instance[33],boot[33];
 if(!w||w->compositor!=compositor||!lww_presentable(s,e)||w->uncertain||!compositor->session_active||!output->enabled)return;
 o=output_find(w,output);
 if(!o||o->generation!=s->output_generation||s->connection!=w->connection||s->scene_generation!=w->scene_generation||memcmp(w->instance,s->instance,16)||memcmp(w->boot,s->boot,16))return;
 for(i=0;i<s->clients;i++){
  alive=false;for(j=0;j<CLIENT_CACHE;j++)if(w->client[j].alive&&!memcmp(&w->client[j].id,&s->mapped[i],sizeof s->mapped[i]))alive=true;
  if(!alive)return;
 }
 hex16(instance,s->instance);hex16(boot,s->boot);
 append(&m,"{\"abi\":2,\"type\":\"presented-scene\",\"instance\":\"%s\",\"boot\":\"%s\",\"connection\":%"PRIu64",\"weston\":[%u,%u,%u,%"PRIu64"],\"output\":%u,\"output_name\":\"%s\",\"output_size\":[%d,%d],\"scene_generation\":%"PRIu64",\"output_generation\":%"PRIu64",\"serial\":%"PRIu64",\"capture_ns\":%"PRIu64",\"submit_ns\":%"PRIu64",\"presented_ns\":%"PRIu64",\"clock\":%d,\"sequence\":%u,\"msc\":%"PRIu64",\"flags\":%u,\"render_path\":%u,\"views\":[",instance,boot,s->connection,s->compositor.pid,s->compositor.uid,s->compositor.gid,s->compositor.starttime,s->output,s->output_name,s->output_width,s->output_height,s->scene_generation,s->output_generation,s->serial,s->capture_ns,s->submit_ns,e->presented_ns,e->clock_id,e->sequence,e->msc,e->flags,s->render_path);
 for(i=0;i<s->views;i++){const struct lww_view *v=&s->view[i];append(&m,"%s[%"PRIu64",%u,%u,%d,%d,%d,%d,%"PRIu64",%"PRIu64",%u]",i?",":"",v->client,v->surface,v->flags,v->x1,v->y1,v->x2,v->y2,v->commit_count,v->buffer_commit_count,v->n_rects);}
 append(&m,"],\"mapped\":[");
 for(i=0;i<s->clients;i++){const struct lww_identity *id=&s->mapped[i];append(&m,"%s[%"PRIu64",%u,%u,%u,%"PRIu64"]",i?",":"",id->client,id->pid,id->uid,id->gid,id->starttime);}
 append(&m,"]}");if(m.good)emit(w,m.data,m.used);else disconnect_witness(w);
}
static const struct lww_api api={LWW_ABI,sizeof(struct lww_scene),capture,cancel,presented};
struct enumeration{struct witness *w;size_t count;};
static enum wl_iterator_result existing_resource(struct wl_resource *resource,void *data)
{
 struct enumeration *state=data;struct witness *w=state->w;
 if(++state->count>1024){w->uncertain=true;return WL_ITERATOR_STOP;}
 if(!strcmp(wl_resource_get_class(resource),"wl_surface"))add_surface(w,wl_resource_get_user_data(resource));
 return w->uncertain?WL_ITERATOR_STOP:WL_ITERATOR_CONTINUE;
}
static int connect_peer(void *data)
{
 struct witness *w=data;struct sockaddr_un address={.sun_family=AF_UNIX};struct stat st;struct group *group;struct ucred peer;socklen_t length=sizeof peer;
 char raw[384],instance[33],boot[33];int fd,n;wl_event_source_timer_update(w->retry,250);
 if(w->socket>=0){char byte;if(recv(w->socket,&byte,1,MSG_DONTWAIT|MSG_PEEK)!=-1||errno!=EAGAIN)disconnect_witness(w);return 0;}
 group=getgrnam("mirror");
 if(!group||lstat(ENDPOINT,&st)||!S_ISSOCK(st.st_mode)||st.st_uid!=0||st.st_gid!=group->gr_gid||(st.st_mode&07777)!=0660||w->connection==UINT64_MAX)return 0;
 fd=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0);if(fd<0)return 0;
 memcpy(address.sun_path,ENDPOINT,sizeof ENDPOINT);
 if(connect(fd,(struct sockaddr*)&address,sizeof address)||getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&peer,&length)||length!=sizeof peer||peer.uid!=0){close(fd);return 0;}
 w->socket=fd;w->connection++;hex16(instance,w->instance);hex16(boot,w->boot);
 n=snprintf(raw,sizeof raw,"{\"abi\":2,\"type\":\"hello\",\"instance\":\"%s\",\"boot\":\"%s\",\"connection\":%"PRIu64",\"weston\":[%u,%u,%u,%"PRIu64"],\"clock\":%d}",instance,boot,w->connection,w->identity.pid,w->identity.uid,w->identity.gid,w->identity.starttime,CLOCK_MONOTONIC);
 if(n>0&&(size_t)n<sizeof raw)emit(w,raw,(size_t)n);else disconnect_witness(w);return 0;
}
static void destroy(struct wl_listener *listener,void *data)
{
 struct witness *w=wl_container_of(listener,w,destroy);size_t i;(void)data;
 disconnect_witness(w);if(w->retry)wl_event_source_remove(w->retry);
 wl_list_remove(&w->client_create.link);wl_list_remove(&w->surface_create.link);wl_list_remove(&w->output_create.link);wl_list_remove(&w->output_destroy.link);wl_list_remove(&w->heads_changed.link);wl_list_remove(&w->destroy.link);
 for(i=0;i<SURFACE_CACHE;i++)if(w->surface[i].surface)remove_surface(&w->surface[i]);
 for(i=0;i<CLIENT_CACHE;i++)if(w->client[i].client){wl_list_remove(&w->client[i].destroy.link);if(w->client[i].event)wl_event_source_remove(w->client[i].event);if(w->client[i].pidfd>=0)close(w->client[i].pidfd);}
 singleton=NULL;free(w);
}
WL_EXPORT int wet_module_init(struct weston_compositor *compositor,int *argc,char *argv[])
{
 struct witness *w;struct wl_client *client;struct weston_output *output;(void)argc;(void)argv;
 /* This executes after exec in the actual Weston process, before authority fds/API. */
 if(singleton||prctl(PR_SET_DUMPABLE,0)||prctl(PR_GET_DUMPABLE)!=0||compositor->presentation_clock!=CLOCK_MONOTONIC)return -1;
 w=calloc(1,sizeof *w);if(!w)return -1;w->socket=-1;w->compositor=compositor;
 w->identity.pid=(uint32_t)getpid();w->identity.uid=getuid();w->identity.gid=getgid();
 if(getrandom(w->instance,sizeof w->instance,0)!=sizeof w->instance||!boot_id(w->boot)||!read_starttime(getpid(),&w->identity.starttime)){free(w);return -1;}
 w->retry=wl_event_loop_add_timer(wl_display_get_event_loop(compositor->wl_display),connect_peer,w);if(!w->retry){free(w);return -1;}
 w->client_create.notify=client_create;wl_display_add_client_created_listener(compositor->wl_display,&w->client_create);
 w->surface_create.notify=surface_create;wl_signal_add(&compositor->create_surface_signal,&w->surface_create);
 w->output_create.notify=output_create;wl_signal_add(&compositor->output_created_signal,&w->output_create);
 w->output_destroy.notify=output_destroy;wl_signal_add(&compositor->output_destroyed_signal,&w->output_destroy);
 w->heads_changed.notify=heads_changed;wl_signal_add(&compositor->output_heads_changed_signal,&w->heads_changed);
 w->destroy.notify=destroy;wl_signal_add(&compositor->destroy_signal,&w->destroy);singleton=w;
 wl_client_for_each(client,wl_display_get_client_list(compositor->wl_display)){
  struct enumeration state={w,0};if(!add_client(w,client))break;wl_client_for_each_resource(client,existing_resource,&state);if(w->uncertain)break;
 }
 wl_list_for_each(output,&compositor->output_list,link)add_output(w,output);
 if(weston_plugin_api_register(compositor,LWW_API,&api,sizeof api)){destroy(&w->destroy,NULL);return -1;}
 wl_event_source_timer_update(w->retry,1);return 0;
}
