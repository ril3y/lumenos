/* SPDX-License-Identifier: MIT
 * Host model includes the real module against pinned private Weston headers.
 * Only Wayland data objects/socketpairs are created, never Weston/DRM/target execution.
 */
#include "../module.c"
#include "../surface-commit.h"
#include <assert.h>
bool weston_surface_is_mapped(struct weston_surface *s){return s->is_mapped;}
static void drain(int fd){char b[LWW_PACKET];while(recv(fd,b,sizeof b,MSG_DONTWAIT)>0){} }
static ssize_t packet(int fd,char *b){ssize_t n=recv(fd,b,LWW_PACKET,MSG_DONTWAIT);if(n>=0)b[n]=0;return n;}
int main(void)
{
 struct witness w={.socket=-1,.connection=1};
 struct weston_compositor compositor={.presentation_clock=CLOCK_MONOTONIC,.session_active=true};
 struct weston_output output={.id=0,.name="fixture",.enabled=true,.width=1080,.height=1920};
 struct weston_surface surface[2]={{0}};
 struct weston_paint_node nodes[LWW_VIEWS+1]={0};
 struct wl_display *display=wl_display_create();struct wl_client *clients[2];
 struct lww_scene old,current;struct lww_event event;int pair[2],clientfd[2][2];size_t i;
 char buffer[LWW_PACKET+1];uint64_t start;
 assert(display);assert(prctl(PR_SET_DUMPABLE,0)==0&&prctl(PR_GET_DUMPABLE)==0);
 assert(read_starttime(getpid(),&start)&&start>0);
 compositor.wl_display=display;output.compositor=&compositor;
 w.compositor=&compositor;w.identity=(struct lww_identity){.pid=getpid(),.uid=getuid(),.gid=getgid(),.starttime=start};w.instance[0]=1;w.boot[0]=2;singleton=&w;
 assert(socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC,0,pair)==0);w.socket=pair[0];
 pixman_region32_init_rect(&output.region,0,0,1080,1920);
 wl_list_init(&output.paint_node_z_order_list);add_output(&w,&output);
 for(i=0;i<2;i++){
  assert(socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,clientfd[i])==0);
  clients[i]=wl_client_create(display,clientfd[i][0]);assert(clients[i]);
  surface[i].resource=wl_resource_create(clients[i],&wl_surface_interface,4,2);assert(surface[i].resource);
  surface[i].compositor=&compositor;surface[i].is_mapped=true;wl_signal_init(&surface[i].commit_signal);wl_signal_init(&surface[i].destroy_signal);wl_signal_init(&surface[i].map_signal);wl_signal_init(&surface[i].unmap_signal);
  add_surface(&w,&surface[i]);assert(!w.uncertain);
  lww_surface_committed(&surface[i],true);wl_signal_emit(&surface[i].commit_signal,&surface[i]);
  assert(w.surface[i].commits==1&&w.surface[i].buffers==1);
 }
 assert(w.client[0].id.pid==(uint32_t)getpid()&&w.client[0].id.starttime==start&&w.client[0].pidfd>=0);
 nodes[0].surface=&surface[0];pixman_region32_init_rect(&nodes[0].visible,0,0,1080,1920);
 wl_list_insert(output.paint_node_z_order_list.prev,&nodes[0].z_order_link);
 capture(&compositor,&output,&old,LWW_RENDERED);assert(old.valid&&old.clients==2&&old.views==1);
 assert(old.render_path==LWW_RENDERED&&old.view[0].commit_count==1&&old.view[0].buffer_commit_count==1&&old.view[0].n_rects==1&&(old.view[0].flags&8));
 assert(old.view[0].client==w.client[0].id.client&&old.mapped[1].client==w.client[1].id.client);
 /* A hidden/occluded second mapped client remains recorded even with no paint node. */
 surface[1].is_mapped=false;capture(&compositor,&output,&current,LWW_RENDERED);assert(current.valid&&current.clients==1);assert(old.clients==2);
 /* Non-buffer applied state increments only the total, without relabeling old snapshots. */
 lww_surface_committed(&surface[0],false);wl_signal_emit(&surface[0].commit_signal,&surface[0]);
 assert(w.surface[0].commits==2&&w.surface[0].buffers==1&&old.view[0].commit_count==1);
 capture(&compositor,&output,&current,LWW_FB_REUSED);assert(current.render_path==LWW_FB_REUSED&&current.view[0].commit_count==2);
 /* Two rectangles have the same extents as a full output but contain a hole. */
 pixman_region32_clear(&nodes[0].visible);pixman_region32_union_rect(&nodes[0].visible,&nodes[0].visible,0,0,1080,900);
 pixman_region32_union_rect(&nodes[0].visible,&nodes[0].visible,0,1000,1080,920);
 capture(&compositor,&output,&current,LWW_DIRECT_SCANOUT);assert(current.view[0].n_rects==2&&!(current.view[0].flags&8));
 pixman_region32_clear(&nodes[0].visible);pixman_region32_union_rect(&nodes[0].visible,&nodes[0].visible,0,0,1080,1920);
 capture(&compositor,&output,&current,0);assert(!current.valid);
 capture(&compositor,&output,&current,LWW_RENDERED);
 drain(pair[1]);
 current.submit_ns=current.capture_ns+1;event=(struct lww_event){.presented_ns=current.submit_ns+1,.msc=4,.sequence=4,.flags=7,.clock_id=CLOCK_MONOTONIC};
 presented(&compositor,&output,&current,&event);assert(packet(pair[1],buffer)>0&&strstr(buffer,"presented-scene")&&strstr(buffer,"\"sequence\":4"));
 wl_signal_emit_mutable(&surface[0].map_signal,&surface[0]);drain(pair[1]);
 presented(&compositor,&output,&current,&event);assert(packet(pair[1],buffer)<0);
 capture(&compositor,&output,&current,LWW_RENDERED);current.submit_ns=current.capture_ns+1;event.presented_ns=current.submit_ns+1;
 heads_changed(&w.heads_changed,&output);drain(pair[1]);presented(&compositor,&output,&current,&event);assert(packet(pair[1],buffer)<0);
 capture(&compositor,&output,&current,LWW_RENDERED);current.submit_ns=current.capture_ns+1;event.presented_ns=current.submit_ns+1;
 w.connection++;presented(&compositor,&output,&current,&event);assert(packet(pair[1],buffer)<0);w.connection--;
 w.instance[0]++;presented(&compositor,&output,&current,&event);assert(packet(pair[1],buffer)<0);w.instance[0]--;
 output.enabled=false;presented(&compositor,&output,&current,&event);assert(packet(pair[1],buffer)<0);
 capture(&compositor,&output,&old,LWW_RENDERED);assert(!old.valid);output.enabled=true;
 output_destroy(&w.output_destroy,&output);drain(pair[1]);add_output(&w,&output);
 presented(&compositor,&output,&current,&event);assert(packet(pair[1],buffer)<0); /* generation never guessed */
 for(i=1;i<LWW_VIEWS+1;i++){
  nodes[i].surface=&surface[0];pixman_region32_init(&nodes[i].visible);wl_list_insert(output.paint_node_z_order_list.prev,&nodes[i].z_order_link);
 }
 capture(&compositor,&output,&old,LWW_RENDERED);assert(!old.valid&&old.views<=LWW_VIEWS);drain(pair[1]);
 for(i=1;i<LWW_VIEWS+1;i++){wl_list_remove(&nodes[i].z_order_link);pixman_region32_fini(&nodes[i].visible);}
 capture(&compositor,&output,&current,LWW_RENDERED);assert(current.valid);
 /* Oversized metadata is refused rather than partially sent or queued. */
 assert(!emit(&w,buffer,LWW_PACKET+1)&&w.socket<0);close(pair[1]);
 assert(socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC,0,pair)==0);w.socket=pair[0];w.connection++;
 /* Exhaust a real local seqpacket buffer: overflow closes delivery generation. */
 memset(buffer,'x',sizeof buffer);
 for(i=0;i<10000&&w.socket>=0;i++)emit(&w,buffer,LWW_PACKET);
 assert(w.socket<0);drain(pair[1]);
 surface[0].witness_commit_count=UINT64_MAX;
 lww_surface_committed(&surface[0],true);
 assert(surface[0].witness_commit_overflow&&surface[0].witness_commit_count==UINT64_MAX);
 wl_signal_emit(&surface[0].commit_signal,&surface[0]);assert(w.uncertain);
 for(i=0;i<2;i++){wl_client_destroy(clients[i]);close(clientfd[i][1]);}
 pixman_region32_fini(&output.region);pixman_region32_fini(&nodes[0].visible);close(pair[1]);wl_display_destroy(display);singleton=NULL;
 puts("pinned-header scene/client/pidfd/generation/DPMS/overflow model PASS");return 0;
}
