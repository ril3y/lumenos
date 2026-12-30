/* Host-only tests. No WPE ABI, actual unit or compositor qualification. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <dirent.h>
#include "../../services/cog-native-ack/ack-wire.c"
#include "../../services/cog-native-ack/ack-client.c"
static const char *body="{\"indicator_seq\":1,\"voice_seq\":2,\"indicator\":\"shown\",\"voice\":\"cleared\"}";
static const char *hex="0123456789abcdef0123456789abcdef";
static unsigned tests;
#define CHECK(x) do { tests++; assert(x); } while(0)
static void make_challenge(char *s,size_t size) {
    snprintf(s,size,"{\"type\":\"renderer-challenge\",\"schema\":1,\"boot\":\"01234567-89ab-cdef-0123-456789abcdef\",\"control_generation\":\"%s\",\"launch_generation\":\"%s\",\"bridge_instance\":\"%s\",\"nonce\":\"%s\"}",hex,hex,hex,hex);
}
static void attach(struct ack_client *c,int *other) {
    int fd[2]; CHECK(socketpair(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0,fd)==0);
    memset(c,0,sizeof *c); c->fd=fd[0]; *other=fd[1]; c->phase=ACK_CHALLENGE; strcpy(c->bridge,hex); c->began=10;
}
static void challenge(struct ack_client *c,int other) {
    char json[1024];make_challenge(json,sizeof json); uint32_t size=htonl((uint32_t)strlen(json));
    CHECK(write(other,&size,2)==2); CHECK(ack_client_pump(c,11)); CHECK(c->phase==ACK_CHALLENGE);
    CHECK(write(other,(char*)&size+2,2)==2);CHECK(write(other,json,strlen(json))==(ssize_t)strlen(json));
    CHECK(ack_client_pump(c,12));CHECK(c->phase==ACK_READY);
}
static void parsers(void) {
    CHECK(ack_body_valid(body,strlen(body)));
    const char *bad[]={"{}","null","[]","{\"indicator_seq\":0}",
      "{\"indicator_seq\":true,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\"}",
      "{\"indicator_seq\":-1,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\"}",
      "{\"indicator_seq\":01,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\"}",
      "{\"indicator_seq\":1.0,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\"}",
      "{\"indicator_seq\":9007199254740992,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\"}",
      "{\"indicator_seq\":1,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\",\"indicator_seq\":1}",
      "{\"indicator_seq\":1,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\",\"secret\":1}",
      "{\"indicator_seq\":1,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\",\"epoch\":null}",
      "{\"indicator_seq\":1,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\"}x"};
    for(size_t i=0;i<sizeof bad/sizeof *bad;i++) CHECK(!ack_body_valid(bad[i],strlen(bad[i])));
    for(size_t n=0;n<strlen(body);n++) CHECK(!ack_body_valid(body,n));
    char json[2049]; snprintf(json,sizeof json,"{\"indicator_seq\":9007199254740991,\"voice_seq\":0,\"indicator\":\"hidden\",\"voice\":\"shown\",\"epoch\":\"%s\",\"card\":{\"publisher\":\"app_a\",\"id\":\"playing\",\"revision\":1,\"generation\":\"%s\",\"state\":\"shown\"}}",hex,hex);
    CHECK(ack_body_valid(json,strlen(json)));
    char long_id[66];memset(long_id,'a',64);long_id[64]=0;
    char identifier_body[1024];snprintf(identifier_body,sizeof identifier_body,"{\"indicator_seq\":1,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\",\"card\":{\"publisher\":\"%s\",\"id\":\"x\",\"revision\":1,\"generation\":\"%s\",\"state\":\"shown\"}}",long_id,hex);
    CHECK(ack_body_valid(identifier_body,strlen(identifier_body)));
    long_id[64]='a';long_id[65]=0;snprintf(identifier_body,sizeof identifier_body,"{\"indicator_seq\":1,\"voice_seq\":0,\"indicator\":\"shown\",\"voice\":\"hidden\",\"card\":{\"publisher\":\"%s\",\"id\":\"x\",\"revision\":1,\"generation\":\"%s\",\"state\":\"shown\"}}",long_id,hex);
    CHECK(!ack_body_valid(identifier_body,strlen(identifier_body)));
    char *revision=strstr(json,"\"revision\":1");revision[11]='0';CHECK(!ack_body_valid(json,strlen(json)));revision[11]='1';
    size_t n=strlen(body);memcpy(json,body,n);memset(json+n,' ',1024-n);CHECK(ack_body_valid(json,1024));CHECK(!ack_body_valid(json,1025));
    memcpy(json,body,n);json[n-1]=0;CHECK(!ack_body_valid(json,n));
    struct ack_challenge c;make_challenge(json,sizeof json);CHECK(ack_challenge_parse(json,strlen(json),hex,&c));
    CHECK(!ack_challenge_parse(json,strlen(json),"ffffffffffffffffffffffffffffffff",&c));
    for(size_t i=0;i<strlen(json);i++) CHECK(!ack_challenge_parse(json,i,hex,&c));
    make_challenge(json,sizeof json);char *schema=strstr(json,"\"schema\":1");schema[9]='2';CHECK(!ack_challenge_parse(json,strlen(json),hex,&c));schema[9]='1';
    CHECK(ack_challenge_parse(json,strlen(json),hex,&c));
    char envelope[2049];CHECK(ack_envelope(envelope,sizeof envelope,&c,hex,hex,1,100,body,strlen(body))>0);
    CHECK(strstr(envelope,"\"schema\":1")!=NULL);CHECK(strstr(envelope,"\"ack\":{")!=NULL);
    CHECK(ack_envelope(envelope,16,&c,hex,hex,1,100,body,strlen(body))<0);
    CHECK(ack_envelope(envelope,sizeof envelope,&c,hex,hex,0,100,body,strlen(body))<0);
    CHECK(ack_envelope(envelope,sizeof envelope,&c,hex,hex,UINT64_C(9007199254740992),100,body,strlen(body))<0);
    CHECK(ack_envelope(envelope,sizeof envelope,&c,hex,hex,1,-1,body,strlen(body))<0);
    CHECK(!ack_hex32("ABCDEF0123456789abcdef0123456789"));
}
static unsigned fd_count(void) {
    DIR *directory=opendir("/proc/self/fd");CHECK(directory!=NULL);unsigned count=0;
    while(readdir(directory)) count++;
    closedir(directory);return count;
}
static void transport(void) {
    int production_fd=connection_socket();CHECK(production_fd>=0);
    CHECK(fcntl(production_fd,F_GETFD)&FD_CLOEXEC);CHECK(fcntl(production_fd,F_GETFL)&O_NONBLOCK);
    close(production_fd);
    struct ack_client c;int other;attach(&c,&other);challenge(&c,other);
    CHECK(fcntl(c.fd,F_GETFD)&FD_CLOEXEC); CHECK(fcntl(c.fd,F_GETFL)&O_NONBLOCK);
    CHECK(ack_client_submit(&c,hex,body,strlen(body),20)); CHECK(c.counter==1);
    CHECK(ack_client_pump(&c,21));char bytes[4096];ssize_t n=read(other,bytes,sizeof bytes);CHECK(n>4);
    uint32_t len;memcpy(&len,bytes,4);CHECK(ntohl(len)==(uint32_t)n-4);CHECK(memmem(bytes,(size_t)n,"\"counter\":1",11)!=NULL);
    CHECK(ack_client_submit(&c,hex,body,strlen(body),22));CHECK(ack_client_pump(&c,22+ACK_DEADLINE_NS)==false);CHECK(c.fd==-1);close(other);
    attach(&c,&other);CHECK(!ack_client_pump(&c,10+ACK_DEADLINE_NS));CHECK(c.fd==-1);close(other);
    attach(&c,&other);challenge(&c,other);CHECK(!ack_client_pump(&c,9));CHECK(c.fd==-1);close(other);
    attach(&c,&other);challenge(&c,other);for(unsigned i=0;i<ACK_QUEUE_MAX;i++) CHECK(ack_client_submit(&c,hex,body,strlen(body),30));
    CHECK(!ack_client_submit(&c,hex,body,strlen(body),30));CHECK(c.fd==-1);CHECK(c.count==0);close(other);
    attach(&c,&other);challenge(&c,other);char fill[2048];memset(fill,'x',sizeof fill);
    while(send(c.fd,fill,sizeof fill,MSG_DONTWAIT|MSG_NOSIGNAL)>0) {}
    CHECK(ack_client_submit(&c,hex,body,strlen(body),30));CHECK(ack_client_pump(&c,31));CHECK(c.count==1);
    CHECK(!ack_client_pump(&c,30+ACK_DEADLINE_NS));CHECK(c.fd==-1);close(other);
    attach(&c,&other);uint32_t oversized=htonl(2049);CHECK(write(other,&oversized,4)==4);CHECK(!ack_client_pump(&c,20));CHECK(c.fd==-1);close(other);
    attach(&c,&other);close(other);CHECK(!ack_client_pump(&c,20));CHECK(c.fd==-1);
    attach(&c,&other);challenge(&c,other);CHECK(write(other,"x",1)==1);CHECK(!ack_client_pump(&c,20));CHECK(c.fd==-1);close(other);
    attach(&c,&other);challenge(&c,other);CHECK(!ack_client_submit(&c,hex,"{}",2,30));CHECK(c.fd==-1);close(other);
    attach(&c,&other);if(geteuid()!=0) CHECK(!peer(&c));ack_client_close(&c);close(other);
    attach(&c,&other);
    int passed=open("/dev/null",O_RDONLY|O_CLOEXEC);CHECK(passed>=0);
    char control[CMSG_SPACE(sizeof(int))]={0},data='x';struct iovec io={&data,1};struct msghdr msg={.msg_iov=&io,.msg_iovlen=1,.msg_control=control,.msg_controllen=sizeof control};
    struct cmsghdr *h=CMSG_FIRSTHDR(&msg);h->cmsg_level=SOL_SOCKET;h->cmsg_type=SCM_RIGHTS;h->cmsg_len=CMSG_LEN(sizeof(int));memcpy(CMSG_DATA(h),&passed,sizeof passed);
    unsigned before_fds=fd_count();CHECK(sendmsg(other,&msg,0)==1);CHECK(!ack_client_pump(&c,20));CHECK(c.fd==-1);CHECK(fd_count()==before_fds-1);close(passed);close(other);
    attach(&c,&other);char command[128];snprintf(command,sizeof command,"test ! -e /proc/self/fd/%d",c.fd);
    pid_t child=fork();CHECK(child>=0);if(!child) {execl("/bin/sh","sh","-c",command,NULL);_exit(127);}int status;CHECK(waitpid(child,&status,0)==child);CHECK(WIFEXITED(status)&&WEXITSTATUS(status)==0);ack_client_close(&c);close(other);
}
int main(void) {parsers();transport();printf("wire/client: %u assertions PASS (host only)\n",tests);}
