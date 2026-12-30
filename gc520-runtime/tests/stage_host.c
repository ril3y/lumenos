/* SPDX-License-Identifier: MIT */
#define _GNU_SOURCE
#include "stage.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
/* Include the production unit to pin its static atomic emitter boundary too. */
#include "../src/stage.c"
static unsigned checks;
static int diagnostic_fd=2;
static int socket_stderr;
static const char *fake_input;
static size_t fake_left;
#define CHECK(c) do{++checks;if(!(c)){dprintf(diagnostic_fd,"stage test line %d\n",__LINE__);exit(2);}}while(0)
int __wrap_open(const char *,int,...);
void *__wrap_mmap(void *,size_t,int,int,int,off_t);
int __wrap_munmap(void *,size_t);
int __wrap_fstat(int,struct stat *);
int __real_fstat(int,struct stat *);
ssize_t __wrap_read(int,void *,size_t);
ssize_t __real_read(int,void *,size_t);
ssize_t __wrap_read(int fd,void *out,size_t n)
{if(fd==0 && fake_input){if(!fake_left){errno=EAGAIN;return -1;}if(n>fake_left)n=fake_left;memcpy(out,fake_input,n);fake_input+=n;fake_left-=n;return (ssize_t)n;}return __real_read(fd,out,n);}
int __wrap_fstat(int fd,struct stat *info)
{int result=__real_fstat(fd,info);if(!result && fd==STDERR_FILENO && socket_stderr)info->st_mode=S_IFSOCK|0600;return result;}
int __wrap_open(const char *path,int flags,...)
{static const char boot[]="11111111-2222-3333-4444-555555555555\n";int fd;CHECK(!strcmp(path,"/proc/sys/kernel/random/boot_id") && flags==(O_RDONLY|O_CLOEXEC|O_NOFOLLOW));fd=memfd_create("fake-boot-id",MFD_CLOEXEC);CHECK(fd>=3 && write(fd,boot,sizeof(boot)-1u)==(ssize_t)(sizeof(boot)-1u) && lseek(fd,0,SEEK_SET)==0);return fd;}
void *__wrap_mmap(void *where,size_t bytes,int prot,int flags,int fd,off_t offset)
{void *p=malloc(bytes);CHECK(!where && p && prot==PROT_READ && flags==MAP_PRIVATE && offset==0);CHECK(pread(fd,p,bytes,0)==(ssize_t)bytes);return p;}
int __wrap_munmap(void *p,size_t bytes)
{CHECK(p && bytes);free(p);return 0;}
static int blob(const char *raw,size_t n,int seals)
{int fd=memfd_create("stage-host-input",MFD_CLOEXEC|MFD_ALLOW_SEALING);CHECK(fd>=3);CHECK(!ftruncate(fd,(off_t)n));if(raw)CHECK(pwrite(fd,raw,n,0)==(ssize_t)n);if(seals)CHECK(!fcntl(fd,F_ADD_SEALS,F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL));return fd;}
static void config(char *out,size_t n,const char *boot,const char *extra)
{int got=snprintf(out,n,"{\"v\":1,\"run\":\"app-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\",\"instance\":\"bbbbbbbbbbbbbbbb\",\"boot\":\"%s\",\"control_generation\":\"cccccccccccccccccccccccccccccccc\",\"own_epoch\":\"dddddddddddddddddddddddddddddddd\",\"ind_seq\":7,\"state\":\"mic-listening\",\"first_frame_deadline_ns\":3000000000,\"deadline_ns\":6000000000%s}",boot,extra);CHECK(got>0 && (size_t)got<n);}
static int open_stage(struct gp_stage *s,const char *raw,int sealed_video)
{int fds[]={blob(raw,strlen(raw),1),blob(NULL,64,sealed_video),blob(NULL,GP_STAGE_ATLAS_BYTES,1),-1};return gp_stage_open(s,fds,1000000000ull);}
static int command_from(struct gp_stage *s,const struct gp_stage *sender,const char *type,uint64_t seq,const char *state,uint64_t now)
{char raw[512];int n;if(!strcmp(type,"stop"))n=snprintf(raw,sizeof(raw),"{\"t\":\"stop\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\"}",sender->run,sender->instance,sender->epoch);
 else n=snprintf(raw,sizeof(raw),"{\"t\":\"%s\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\",\"ind_seq\":%"PRIu64",\"state\":\"%s\"}",type,sender->run,sender->instance,sender->epoch,seq,state);
 CHECK(n>0 && n<(int)sizeof(raw));return gp_stage_command(s,raw,(size_t)n,now);}
static int command(struct gp_stage *s,const char *type,uint64_t seq,const char *state,uint64_t now)
{return command_from(s,s,type,seq,state,now);}
static void replace(char *out,size_t cap,const char *raw,const char *needle,const char *value)
{const char *at=strstr(raw,needle);int n;CHECK(at);n=snprintf(out,cap,"%.*s%s%s",(int)(at-raw),raw,value,at+strlen(needle));CHECK(n>0 && (size_t)n<cap);}
static size_t wire(char *out,size_t cap,const struct gp_stage *s,const char *type,uint64_t seq,const char *state)
{int n;if(!strcmp(type,"stop"))n=snprintf(out,cap,"{\"t\":\"stop\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\"}\n",s->run,s->instance,s->epoch);
 else n=snprintf(out,cap,"{\"t\":\"overlay\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\",\"ind_seq\":%"PRIu64",\"state\":\"%s\"}\n",s->run,s->instance,s->epoch,seq,state);
 CHECK(n>0 && (size_t)n<cap);return (size_t)n;}
int main(void)
{
 struct gp_stage s;const char *boot="11111111-2222-3333-4444-555555555555";char raw[4096],output[4096];int original[3],flags[3],in[2],out[2],err[2];ssize_t n;
 for(int i=0;i<3;++i){original[i]=dup(i);CHECK(original[i]>=3);flags[i]=fcntl(i,F_GETFL);CHECK(flags[i]>=0);}
 diagnostic_fd=original[2];
 CHECK(!pipe2(in,O_NONBLOCK|O_CLOEXEC) && !pipe2(out,O_NONBLOCK|O_CLOEXEC) && !pipe2(err,O_NONBLOCK|O_CLOEXEC));CHECK(dup2(in[0],0)==0 && dup2(out[1],1)==1 && dup2(err[1],2)==2);
 {int old=fcntl(2,F_GETFL);CHECK(old>=0 && !fcntl(2,F_SETFL,old&~O_NONBLOCK));socket_stderr=1;CHECK(gp_stage_stdio()==-EINVAL && !(fcntl(2,F_GETFL)&O_NONBLOCK));socket_stderr=0;CHECK(!fcntl(2,F_SETFL,old));}
 {int fds[4];char *good[]={"p","--stage-v1","--config-fd","3","--video-fd","4","--atlas-fd","5"};
  CHECK(!gp_stage_arguments(8,good,fds) && fds[0]==3 && fds[1]==4 && fds[2]==5 && fds[3]==-1);
  good[7]="3";CHECK(gp_stage_arguments(8,good,fds)==-EINVAL);good[7]="05";CHECK(gp_stage_arguments(8,good,fds)==-EINVAL);
  good[7]="5";good[6]="--file";CHECK(gp_stage_arguments(8,good,fds)==-EINVAL);
 }
 config(raw,sizeof(raw),boot,"");CHECK(!open_stage(&s,raw,1));
 {char exact[513];memset(exact,'x',sizeof(exact));exact[511]='\n';CHECK(!emit(&s,exact,512));CHECK(read(out[0],output,sizeof(output))==512);CHECK(emit(&s,exact,513)==-EOVERFLOW);CHECK(read(out[0],output,sizeof(output))<0 && errno==EAGAIN);}
 CHECK(gp_stage_progress(&s,s.held,1100000001ull,1,1100000000ull)==-EPROTO);CHECK(read(out[0],output,sizeof(output))<0 && errno==EAGAIN);
 CHECK(s.held.seq==7 && s.held.state==GP_STAGE_LISTENING);
 {struct gp_stage foreign=s;foreign.run[4]='b';CHECK(command_from(&s,&foreign,"overlay",8,"none",1100000000ull)==-EPROTO);foreign=s;foreign.instance[0]='c';CHECK(command_from(&s,&foreign,"overlay",8,"none",1100000000ull)==-EPROTO);foreign=s;foreign.epoch[0]='e';CHECK(command_from(&s,&foreign,"overlay",8,"none",1100000000ull)==-EPROTO);}
 CHECK(command(&s,"overlay",7,"mic-listening",1100000000ull)==-ESTALE);
 CHECK(command(&s,"overlay",6,"none",1100000000ull)==-ESTALE);
 CHECK(!command(&s,"overlay",8,"mic-recording",1100000000ull));
 CHECK(!command(&s,"overlay",8,"mic-recording",1100000000ull));CHECK(command(&s,"overlay",8,"none",1100000000ull)==-EPROTO);
 CHECK(command(&s,"overlay",7,"none",1100000000ull)==-ESTALE);
 CHECK(command(&s,"overlay",9,"invalid",1100000000ull)==-EPROTO);
 CHECK(gp_stage_command(&s,"{\"t\":\"stop\",\"t\":\"stop\"}",23,1100000000ull)==-EPROTO);
 /* A new command may not relabel the old in-flight buffer. */
 CHECK(!gp_stage_progress(&s,(struct gp_stage_tag){7,GP_STAGE_LISTENING},1200000000ull,1,1200000001ull));
 n=read(out[0],output,sizeof(output)-1u);CHECK(n>0 && n<512);output[n]=0;CHECK(strstr(output,"\"ind_seq\":7") && strstr(output,"mic-listening"));
 CHECK(!gp_stage_progress(&s,(struct gp_stage_tag){8,GP_STAGE_RECORDING},1210000000ull,2,1210000001ull));
 n=read(out[0],output,sizeof(output)-1u);CHECK(n>0);output[n]=0;CHECK(strstr(output,"\"pseq\":2") && strstr(output,"mic-recording"));
 CHECK(!gp_stage_progress(&s,(struct gp_stage_tag){8,GP_STAGE_RECORDING},1220000000ull,3,1220000001ull));CHECK(read(out[0],output,sizeof(output))<0 && errno==EAGAIN);
 CHECK(!gp_stage_progress(&s,(struct gp_stage_tag){8,GP_STAGE_RECORDING},1334999999ull,4,1335000000ull));CHECK(read(out[0],output,sizeof(output))<0 && errno==EAGAIN);
 CHECK(!gp_stage_progress(&s,(struct gp_stage_tag){8,GP_STAGE_RECORDING},1335000000ull,5,1335000001ull));n=read(out[0],output,sizeof(output)-1u);CHECK(n>0);output[n]=0;CHECK(strstr(output,"\"pseq\":3"));
 CHECK(gp_stage_progress(&s,(struct gp_stage_tag){8,GP_STAGE_RECORDING},1220000000ull,4,1230000000ull)==-EPROTO);
 CHECK(!gp_stage_tick(&s,3000000001ull));CHECK(gp_stage_tick(&s,6000000000ull)==-ECANCELED && !strcmp(s.reason,"deadline"));
 CHECK(gp_stage_exit(&s,"untrusted",0,5)==-EINVAL && gp_stage_exit(&s,"deadline",-ECANCELED,5)==-EINVAL && gp_stage_exit(&s,"protocol",1,5)==-EINVAL && gp_stage_exit(&s,"protocol",-4096,5)==-EINVAL);
 CHECK(!gp_stage_exit(&s,"deadline",0,5));CHECK(gp_stage_exit(&s,"deadline",0,5)==-EINVAL);CHECK(gp_stage_progress(&s,s.held,1230000000ull,6,1230000001ull)==-EPROTO);
 CHECK(!gp_stage_close(&s));CHECK(!gp_stage_retired(&s));n=read(out[0],output,sizeof(output)-1u);CHECK(n>0);output[n]=0;CHECK(strstr(output,"\"t\":\"exit\"") && strstr(output,"\"t\":\"retired\""));
 CHECK(gp_stage_retired(&s)==-EINVAL);
 config(raw,sizeof(raw),"00000000-0000-0000-0000-000000000000","");CHECK(open_stage(&s,raw,1)==-ESTALE);CHECK(!gp_stage_close(&s));
 config(raw,sizeof(raw),boot,"");CHECK(open_stage(&s,raw,0)==-EINVAL);CHECK(!gp_stage_close(&s));
 config(raw,sizeof(raw),boot,",\"unknown\":1");CHECK(open_stage(&s,raw,1)==-EPROTO);CHECK(!gp_stage_close(&s));
 config(raw,sizeof(raw),boot,",\"v\":1");CHECK(open_stage(&s,raw,1)==-EPROTO);CHECK(!gp_stage_close(&s));
 {static const char *const bad[][2]={{"\"v\":1","\"v\":1.0"},{"\"v\":1","\"v\":true"},{"\"ind_seq\":7","\"ind_seq\":-1"},{"\"ind_seq\":7","\"ind_seq\":07"},{"\"ind_seq\":7","\"ind_seq\":\"7\""},{"\"ind_seq\":7","\"ind_seq\":9007199254740992"},{"\"deadline_ns\":6000000000","\"deadline_ns\":9223372036854775808"},{"\"v\":1,",""},{"\"first_frame_deadline_ns\":3000000000","\"first_frame_deadline_ns\":7000000000"},{"\"deadline_ns\":6000000000","\"deadline_ns\":62000000000"},{"\"deadline_ns\":6000000000","\"deadline_ns\":2000000000"},{"\"first_frame_deadline_ns\":3000000000","\"first_frame_deadline_ns\":3000000001"},{"\"first_frame_deadline_ns\":3000000000","\"first_frame_deadline_ns\":1000000000"},{"\"deadline_ns\":6000000000","\"deadline_ns\":1000000000"}};
  char base[4096],changed[4096];config(base,sizeof(base),boot,"");
  for(unsigned i=0;i<sizeof(bad)/sizeof(bad[0]);++i){replace(changed,sizeof(changed),base,bad[i][0],bad[i][1]);CHECK(open_stage(&s,changed,1)==-EPROTO);CHECK(!gp_stage_close(&s));}
  CHECK(snprintf(changed,sizeof(changed),"%s {}",base)>0);CHECK(open_stage(&s,changed,1)==-EPROTO);CHECK(!gp_stage_close(&s));
 }
 {int need=F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL;const int bits[]={F_SEAL_WRITE,F_SEAL_GROW,F_SEAL_SHRINK,F_SEAL_SEAL};
  config(raw,sizeof(raw),boot,"");
  for(unsigned i=0;i<4;++i){int fds[]={blob(raw,strlen(raw),1),blob(NULL,64,0),blob(NULL,GP_STAGE_ATLAS_BYTES,1),-1};CHECK(!fcntl(fds[1],F_ADD_SEALS,need&~bits[i]));CHECK(gp_stage_open(&s,fds,1000000000ull)==-EINVAL);CHECK(!gp_stage_close(&s));}
  {int fds[]={blob(NULL,4097,1),blob(NULL,64,1),blob(NULL,GP_STAGE_ATLAS_BYTES,1),-1};CHECK(gp_stage_open(&s,fds,1000000000ull)==-EINVAL);CHECK(!gp_stage_close(&s));}
  {int fds[]={blob(raw,strlen(raw),1),blob(NULL,64,1),blob(NULL,GP_STAGE_ATLAS_BYTES-1u,1),-1};CHECK(gp_stage_open(&s,fds,1000000000ull)==-EINVAL);CHECK(!gp_stage_close(&s));}
  {int fds[]={blob(raw,strlen(raw),1),blob(NULL,64,1),blob(NULL,GP_STAGE_ATLAS_BYTES,1),blob(NULL,GP_STAGE_APP_BYTES-1u,1)};CHECK(gp_stage_open(&s,fds,1000000000ull)==-EINVAL);CHECK(!gp_stage_close(&s));}
  {int fds[]={blob(raw,strlen(raw),1),blob(NULL,64,1),blob(NULL,GP_STAGE_ATLAS_BYTES,1),blob(NULL,GP_STAGE_APP_BYTES,1)};CHECK(!gp_stage_open(&s,fds,1000000000ull) && s.overlay && s.overlay_fd==fds[3]);CHECK(!gp_stage_close(&s));for(unsigned i=0;i<4;++i)CHECK(fcntl(fds[i],F_GETFD)<0 && errno==EBADF);}
 }
 config(raw,sizeof(raw),boot,"");CHECK(!open_stage(&s,raw,1));CHECK(gp_stage_tick(&s,3000000000ull)==-ETIMEDOUT && !strcmp(s.reason,"presentation"));CHECK(!gp_stage_close(&s));
 CHECK(!open_stage(&s,raw,1));CHECK(!command(&s,"stop",0,"none",1000000000ull));CHECK(gp_stage_tick(&s,1000000000ull)==-ECANCELED && !strcmp(s.reason,"stop"));CHECK(!gp_stage_close(&s));
 /* Arrival time is unknowable from the pipe: drain a compliant backlog after
  * a decode stall, while bounding total receiver work against a flood. */
 {char pending[32768];size_t size=0;CHECK(!open_stage(&s,raw,1));for(uint64_t seq=8;seq<24;++seq)size+=wire(pending+size,sizeof(pending)-size,&s,"overlay",seq,"none");fake_input=pending;fake_left=size;CHECK(!gp_stage_poll(&s,2100000000ull) && s.held.seq==23);fake_input=NULL;CHECK(!gp_stage_close(&s));
  size=0;CHECK(!open_stage(&s,raw,1));for(uint64_t seq=8;seq<72;++seq)size+=wire(pending+size,sizeof(pending)-size,&s,"overlay",seq,"none");fake_input=pending;fake_left=size;CHECK(!gp_stage_poll(&s,2100000000ull) && s.held.seq==71);fake_input=NULL;CHECK(!gp_stage_close(&s));
  size=0;CHECK(!open_stage(&s,raw,1));for(uint64_t seq=8;seq<73;++seq)size+=wire(pending+size,sizeof(pending)-size,&s,"overlay",seq,"none");fake_input=pending;fake_left=size;CHECK(gp_stage_poll(&s,2100000000ull)==-EOVERFLOW);fake_input=NULL;CHECK(!gp_stage_close(&s));}
 {char lines[1024];size_t used;CHECK(!open_stage(&s,raw,1));used=wire(lines,sizeof(lines),&s,"stop",0,"none");memset(lines+used-1u,' ',512u-used);lines[511]='\n';CHECK(write(in[1],lines,512)==512);CHECK(gp_stage_poll(&s,1100000000ull)==-ECANCELED && !strcmp(s.reason,"stop"));CHECK(!gp_stage_close(&s));
  CHECK(!open_stage(&s,raw,1));used=wire(lines,sizeof(lines),&s,"stop",0,"none");memset(lines+used-1u,' ',513u-used);lines[512]='\n';CHECK(write(in[1],lines,513)==513);CHECK(gp_stage_poll(&s,1100000000ull)==-EPROTO && !s.stopping);CHECK(!gp_stage_close(&s));
  CHECK(!open_stage(&s,raw,1));used=wire(lines,sizeof(lines),&s,"stop",0,"none");lines[used-2u]=0;CHECK(write(in[1],lines,used)==(ssize_t)used);CHECK(gp_stage_poll(&s,1100000000ull)==-EPROTO && !s.stopping);CHECK(!gp_stage_close(&s));
  CHECK(!open_stage(&s,raw,1));used=wire(lines,sizeof(lines),&s,"overlay",8,"mic-listening");used+=wire(lines+used,sizeof(lines)-used,&s,"overlay",9,"mic-recording");used+=wire(lines+used,sizeof(lines)-used,&s,"stop",0,"none");CHECK(write(in[1],lines,used)==(ssize_t)used);CHECK(gp_stage_poll(&s,1100000000ull)==-ECANCELED && s.held.seq==9 && s.held.state==GP_STAGE_RECORDING && !s.input_bytes);CHECK(!gp_stage_close(&s));}
 CHECK(!open_stage(&s,raw,1));CHECK(write(in[1],"{\"t\":",5)==5);CHECK(!gp_stage_poll(&s,1100000000ull) && s.input_bytes==5);CHECK(!gp_stage_close(&s));
 CHECK(!open_stage(&s,raw,1));memset(output,'a',512);CHECK(write(in[1],output,512)==512);CHECK(gp_stage_poll(&s,1100000000ull)==-EOVERFLOW);CHECK(!gp_stage_close(&s));
 CHECK(!open_stage(&s,raw,1));CHECK(!close(in[1]));CHECK(gp_stage_poll(&s,1100000000ull)==-EPIPE);CHECK(!gp_stage_close(&s));CHECK(!close(in[0]));CHECK(!pipe2(in,O_NONBLOCK|O_CLOEXEC) && dup2(in[0],0)==0);
 /* Maximal numeric fields still fit the shared atomic-write bound. */
 CHECK(!open_stage(&s,raw,1));s.pseq=GP_STAGE_MAX_SEQUENCE-1u;CHECK(!gp_stage_progress(&s,(struct gp_stage_tag){GP_STAGE_MAX_SEQUENCE,GP_STAGE_RECORDING},(uint64_t)INT64_MAX-1u,GP_STAGE_MAX_SEQUENCE,(uint64_t)INT64_MAX));n=read(out[0],output,sizeof(output));CHECK(n>256 && n<512);CHECK(!gp_stage_close(&s));
 /* Writer backpressure is terminal, never a blocking wait or fake proof. */
 CHECK(!open_stage(&s,raw,1));memset(output,'x',sizeof(output));while(write(out[1],output,sizeof(output))>0){}CHECK(errno==EAGAIN);
 CHECK(gp_stage_progress(&s,s.held,1100000000ull,1,1100000001ull)==-EIO && s.output_error);CHECK(!gp_stage_close(&s));
 s.exited=1;CHECK(gp_stage_retired(&s)==-EINVAL && !s.retired);
 for(int i=0;i<3;++i){CHECK(dup2(original[i],i)==i);CHECK(!fcntl(i,F_SETFL,flags[i]));CHECK(!close(original[i]));}
 CHECK(!close(in[0]) && !close(in[1]) && !close(out[0]) && !close(out[1]) && !close(err[0]) && !close(err[1]));
 printf("{\"pass\":true,\"assertions\":%u,\"device_execution\":false,\"sealed_fds\":true}\n",checks);return 0;
}
