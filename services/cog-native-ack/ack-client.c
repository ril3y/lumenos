/* Copyright 2026 the LumenOS authors. SPDX-License-Identifier: MIT */
#define _GNU_SOURCE
#include "ack-client.h"
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/random.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <string.h>
#include <stdio.h>
#include <arpa/inet.h>
#include <grp.h>
bool ack_random(char out[33]) {
    unsigned char bytes[16]; size_t done=0;
    while(done<sizeof bytes) { ssize_t n=getrandom(bytes+done,sizeof bytes-done,0); if(n<0 && errno==EINTR) continue; if(n<=0) return false; done+=(size_t)n; }
    const char *hex="0123456789abcdef";
    for(size_t i=0;i<sizeof bytes;i++) { out[i*2]=hex[bytes[i]>>4]; out[i*2+1]=hex[bytes[i]&15]; } out[32]=0; return true;
}
void ack_client_close(struct ack_client *c) {
    if(c->fd>=0) close(c->fd);
    memset(c,0,sizeof *c); c->fd=-1; c->phase=ACK_CLOSED;
}
static bool queue(struct ack_client *c,const char *json,size_t n,int64_t now) {
    if(n>ACK_FRAME_MAX || c->count>=ACK_QUEUE_MAX || c->queued_bytes+n+4>ACK_QUEUE_BYTES) { ack_client_close(c); return false; }
    struct ack_packet *p=&c->queue[c->count++];
    uint32_t size=htonl((uint32_t)n); memcpy(p->bytes,&size,4); memcpy(p->bytes+4,json,n);
    p->len=n+4; p->sent=0; p->created=now; c->queued_bytes+=n+4; return true;
}
static bool peer(struct ack_client *c) {
    struct ucred cred; socklen_t n=sizeof cred;
    return getsockopt(c->fd,SOL_SOCKET,SO_PEERCRED,&cred,&n)==0 && n==sizeof cred && cred.uid==0;
}
static bool hello(struct ack_client *c,int64_t now) {
    if(!peer(c)) return false;
    char json[160]; int n=snprintf(json,sizeof json,"{\"type\":\"renderer-hello\",\"schema\":1,\"bridge_instance\":\"%s\"}",c->bridge);
    c->phase=ACK_CHALLENGE; return n>0 && queue(c,json,(size_t)n,now);
}
static int connection_socket(void) {
    int fd=socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
    if(fd<0) return -1;
    int descriptor_flags=fcntl(fd,F_GETFD), status_flags=fcntl(fd,F_GETFL);
    if(descriptor_flags<0 || status_flags<0 || !(descriptor_flags&FD_CLOEXEC) || !(status_flags&O_NONBLOCK)) {
        close(fd); return -1;
    }
    return fd;
}
bool ack_client_start(struct ack_client *c,int64_t now) {
    memset(c,0,sizeof *c); c->fd=-1;
    /* A root-created peer alone is insufficient authority; the future server
     * must additionally register this process via its root-only registrar. */
    struct stat dir,st;
    struct group *mirror=getgrnam("mirror");
    if(!mirror) return false;
    if(lstat("/run",&dir)||!S_ISDIR(dir.st_mode)||dir.st_uid!=0||(dir.st_mode&0777)!=0755 ||
       lstat(ACK_SOCKET_PATH,&st)||!S_ISSOCK(st.st_mode)||st.st_uid!=0||st.st_gid!=mirror->gr_gid||(st.st_mode&0777)!=0660) return false;
    c->fd=connection_socket();
    if(c->fd<0) return false;
    if((fcntl(c->fd,F_GETFD)&FD_CLOEXEC)==0 || !ack_random(c->bridge)) goto fail;
    c->began=now;
    struct sockaddr_un a={.sun_family=AF_UNIX}; strcpy(a.sun_path,ACK_SOCKET_PATH);
    if(connect(c->fd,(struct sockaddr*)&a,sizeof a)==0) { if(!hello(c,now)) goto fail; }
    else if(errno==EINPROGRESS) c->phase=ACK_CONNECTING;
    /* AF_UNIX EAGAIN means a full listen backlog: refuse, never READY. */
    else goto fail;
    return true;
fail: ack_client_close(c); return false;
}
static bool input(struct ack_client *c) {
    /* recvmsg rejects attached descriptors as well as truncated control. */
    char control[CMSG_SPACE(sizeof(int)*16)]; struct iovec io={c->input+c->received,sizeof c->input-c->received};
    struct msghdr msg={.msg_iov=&io,.msg_iovlen=1,.msg_control=control,.msg_controllen=sizeof control};
    ssize_t n=recvmsg(c->fd,&msg,MSG_DONTWAIT|MSG_CMSG_CLOEXEC);
    bool ancillary=false;
    for(struct cmsghdr *h=CMSG_FIRSTHDR(&msg);n>=0 && h;h=CMSG_NXTHDR(&msg,h)) {
        ancillary=true;
        if(h->cmsg_level==SOL_SOCKET && h->cmsg_type==SCM_RIGHTS && h->cmsg_len>=CMSG_LEN(0)) {
            size_t count=(h->cmsg_len-CMSG_LEN(0))/sizeof(int); int *fds=(int*)CMSG_DATA(h);
            for(size_t i=0;i<count;i++) close(fds[i]);
        }
    }
    if(n<0 && (errno==EAGAIN||errno==EWOULDBLOCK||errno==EINTR)) return true;
    if(n<=0 || ancillary || (msg.msg_flags&(MSG_TRUNC|MSG_CTRUNC)) || c->phase!=ACK_CHALLENGE) return false;
    c->received+=(size_t)n;
    if(c->received>=4) {
        uint32_t size; memcpy(&size,c->input,4); size=ntohl(size);
        if(!size || size>ACK_FRAME_MAX || c->received>size+4) return false;
        if(c->received==size+4) {
            if(c->phase!=ACK_CHALLENGE || !ack_challenge_parse((char*)c->input+4,size,c->bridge,&c->challenge)) return false;
            c->phase=ACK_READY; c->received=0;
        }
    }
    return true;
}
bool ack_client_pump(struct ack_client *c,int64_t now) {
    if(c->phase==ACK_CLOSED) return false;
    if(now<c->began) goto fail;
    if(c->phase!=ACK_READY && now-c->began>=ACK_DEADLINE_NS) goto fail;
    if(c->phase==ACK_CONNECTING) {
        int err=0; socklen_t n=sizeof err;
        if(getsockopt(c->fd,SOL_SOCKET,SO_ERROR,&err,&n) || (err && err!=EINPROGRESS)) goto fail;
        if(err==EINPROGRESS) return true;
        if(!hello(c,now)) goto fail;
    }
    /* At most eight sends and one bounded receive per event-loop turn. */
    while(c->count) {
        struct ack_packet *p=&c->queue[0];
        if(now<p->created || now-p->created>=ACK_DEADLINE_NS) goto fail;
        ssize_t n=send(c->fd,p->bytes+p->sent,p->len-p->sent,MSG_DONTWAIT|MSG_NOSIGNAL);
        if(n<0 && (errno==EAGAIN||errno==EWOULDBLOCK||errno==EINTR)) break;
        if(n<=0) goto fail;
        p->sent+=(size_t)n; if(p->sent<p->len) break;
        c->queued_bytes-=p->len; c->count--; memmove(c->queue,c->queue+1,c->count*sizeof c->queue[0]);
    }
    if(!input(c)) goto fail;
    return true;
fail: ack_client_close(c); return false;
}
bool ack_client_submit(struct ack_client *c,const char nav[33],const char *body,size_t n,int64_t now) {
    if(c->phase!=ACK_READY) return false;
    char json[ACK_FRAME_MAX+1];
    int len=ack_envelope(json,sizeof json,&c->challenge,c->bridge,nav,++c->counter,now,body,n);
    if(len<0) { ack_client_close(c); return false; }
    return queue(c,json,(size_t)len,now);
}
