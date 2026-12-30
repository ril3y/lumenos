/* SPDX-License-Identifier: MIT */
#define _GNU_SOURCE
#include "stage.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

/* Flat ASCII protocol only. All permitted string values are fixed identifiers:
 * rejecting escapes is intentional, not an incomplete parser for app JSON. */
struct field {char key[32],value[96];uint64_t number;int integer;};
struct object {struct field f[16];size_t count;};
static void space(const char **p,const char *end)
{while(*p<end && (**p==' ' || **p=='\t' || **p=='\r' || **p=='\n'))++*p;}
static int string(const char **p,const char *end,char *out,size_t cap)
{
 size_t n=0;
 if(*p==end || *(*p)++!='"')return -EPROTO;
 while(*p<end && **p!='"'){
  unsigned char c=(unsigned char)*(*p)++;
  if(c<32u || c>=127u || c=='\\' || n+1u>=cap)return -EPROTO;
  out[n++]=(char)c;
 }
 if(*p==end)return -EPROTO;
 ++*p;out[n]=0;return 0;
}
static int object(const char *raw,size_t size,struct object *out)
{
 const char *p=raw,*end=raw+size;
 memset(out,0,sizeof(*out));space(&p,end);
 if(p==end || *p++!='{')return -EPROTO;
 for(;;){struct field *f;
  space(&p,end);if(p<end && *p=='}'){++p;break;}
  if(out->count==16)return -EPROTO;
  f=&out->f[out->count];
  if(string(&p,end,f->key,sizeof(f->key)))return -EPROTO;
  for(size_t i=0;i<out->count;++i)if(!strcmp(f->key,out->f[i].key))return -EPROTO;
  space(&p,end);if(p==end || *p++!=':')return -EPROTO;space(&p,end);
  if(p<end && *p=='"'){if(string(&p,end,f->value,sizeof(f->value)))return -EPROTO;}
  else {const char *start=p;f->integer=1;
   while(p<end && *p>='0' && *p<='9'){
    uint64_t digit=(uint64_t)(*p++-'0');
    if(f->number>((uint64_t)INT64_MAX-digit)/10u)return -EPROTO;
    f->number=f->number*10u+digit;
   }
   if(p==start || (p-start>1 && *start=='0'))return -EPROTO;
  }
  ++out->count;space(&p,end);if(p==end)return -EPROTO;
  if(*p=='}'){++p;break;}
  if(*p++!=',')return -EPROTO;
  space(&p,end);if(p==end || *p=='}')return -EPROTO;
 }
 space(&p,end);return p==end?0:-EPROTO;
}
static const struct field *find(const struct object *o,const char *key)
{for(size_t i=0;i<o->count;++i)if(!strcmp(o->f[i].key,key))return &o->f[i];return NULL;}
static const char *text(const struct object *o,const char *key)
{const struct field *f=find(o,key);return f && !f->integer?f->value:NULL;}
static int number(const struct object *o,const char *key,uint64_t *v)
{const struct field *f=find(o,key);if(!f || !f->integer)return -EPROTO;*v=f->number;return 0;}
static int hex(const char *s,size_t n)
{if(!s || strlen(s)!=n)return 0;for(size_t i=0;i<n;++i)if(!((s[i]>='0' && s[i]<='9') || (s[i]>='a' && s[i]<='f')))return 0;return 1;}
static int uuid(const char *s)
{if(!s || strlen(s)!=36)return 0;for(size_t i=0;i<36;++i){if(i==8 || i==13 || i==18 || i==23){if(s[i]!='-')return 0;}else if(!((s[i]>='0' && s[i]<='9') || (s[i]>='a' && s[i]<='f')))return 0;}return 1;}
static int kind(const char *s,enum gp_stage_kind *out)
{if(!s)return -EPROTO;for(unsigned i=0;i<3;++i)if(!strcmp(s,gp_stage_state((enum gp_stage_kind)i))){*out=(enum gp_stage_kind)i;return 0;}return -EPROTO;}
const char *gp_stage_state(enum gp_stage_kind state)
{static const char *const names[]={"none","mic-listening","mic-recording"};return (unsigned)state<3u?names[state]:"invalid";}
static int nonblock(int fd)
{int flags=fcntl(fd,F_GETFL);return flags<0 || fcntl(fd,F_SETFL,flags|O_NONBLOCK)<0?-errno:0;}
int gp_stage_stdio(void)
{
 struct stat in,out,err;
 if(fstat(STDIN_FILENO,&in) || fstat(STDOUT_FILENO,&out) || fstat(STDERR_FILENO,&err) ||
    !S_ISFIFO(in.st_mode) || !S_ISFIFO(out.st_mode) || !S_ISFIFO(err.st_mode))return -EINVAL;
 if(nonblock(STDIN_FILENO) || nonblock(STDOUT_FILENO) || nonblock(STDERR_FILENO))return -EIO;
 return 0;
}
static int sealed(int fd,size_t low,size_t high)
{
 struct stat st;int seals=fcntl(fd,F_GET_SEALS);
 const int need=F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL;
 if(fd<3 || fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<0 ||
    (uint64_t)st.st_size<low || (uint64_t)st.st_size>high || seals<0 || (seals&need)!=need)return -EINVAL;
 return 0;
}
static int descriptor(const char *s,int *out)
{unsigned n=0;if(!s || !*s || (*s=='0' && s[1]))return -EINVAL;for(;*s;++s){if(*s<'0' || *s>'9' || n>((unsigned)INT_MAX-(unsigned)(*s-'0'))/10u)return -EINVAL;n=n*10u+(unsigned)(*s-'0');}if(n<3u)return -EINVAL;*out=(int)n;return 0;}
int gp_stage_arguments(int argc,char **argv,int fds[4])
{
 unsigned seen=0;for(unsigned i=0;i<4;++i)fds[i]=-1;
 if((argc!=8 && argc!=10) || strcmp(argv[1],"--stage-v1"))return -EINVAL;
 for(int i=2;i<argc;i+=2){unsigned slot;
  if(!strcmp(argv[i],"--config-fd"))slot=0;
  else if(!strcmp(argv[i],"--video-fd"))slot=1;
  else if(!strcmp(argv[i],"--atlas-fd"))slot=2;
  else if(!strcmp(argv[i],"--overlay-fd"))slot=3;
  else return -EINVAL;
  if(seen&(1u<<slot) || descriptor(argv[i+1],&fds[slot]))return -EINVAL;
  seen|=1u<<slot;
 }
 if((seen&7u)!=7u)return -EINVAL;
 for(unsigned i=0;i<4;++i)for(unsigned j=0;j<i;++j)if(fds[i]>=0 && fds[i]==fds[j])return -EINVAL;
 return 0;
}
int gp_stage_open(struct gp_stage *s,const int fds[4],uint64_t now)
{
 struct object o;char raw[4097],boot[38];uint64_t version;ssize_t n;int fd;
 const char *run,*instance,*epoch,*boot_text,*control;
 memset(s,0,sizeof(*s));s->config_fd=fds[0];s->video_fd=fds[1];s->atlas_fd=fds[2];s->overlay_fd=fds[3];s->reason="protocol";
 if(sealed(fds[0],1,4096) || sealed(fds[1],1,64u*1024u*1024u) ||
    sealed(fds[2],GP_STAGE_ATLAS_BYTES,GP_STAGE_ATLAS_BYTES) ||
    (fds[3]>=0 && sealed(fds[3],GP_STAGE_APP_BYTES,GP_STAGE_APP_BYTES)))return -EINVAL;
 n=pread(fds[0],raw,sizeof(raw),0);if(n<=0 || n>4096 || object(raw,(size_t)n,&o) || o.count!=10)return -EPROTO;
 run=text(&o,"run");instance=text(&o,"instance");epoch=text(&o,"own_epoch");boot_text=text(&o,"boot");control=text(&o,"control_generation");
 if(number(&o,"v",&version) || version!=1 || !run || strncmp(run,"app-",4) || !hex(run+4,32) ||
    !hex(instance,16) || !hex(epoch,32) || !uuid(boot_text) || !hex(control,32) ||
    number(&o,"ind_seq",&s->held.seq) || s->held.seq>GP_STAGE_MAX_SEQUENCE || kind(text(&o,"state"),&s->held.state) ||
    number(&o,"first_frame_deadline_ns",&s->first_deadline) || number(&o,"deadline_ns",&s->deadline) ||
    !now || s->first_deadline<=now || s->first_deadline>s->deadline || s->first_deadline-now>2000000000ull ||
    s->deadline<=now || s->deadline-now>60000000000ull)return -EPROTO;
 fd=open("/proc/sys/kernel/random/boot_id",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
 if(fd<0)return -errno;
 n=read(fd,boot,sizeof(boot));(void)close(fd);
 if(n!=37 || boot[36]!='\n' || memcmp(boot_text,boot,36))return -ESTALE;
 strcpy(s->run,run);strcpy(s->instance,instance);strcpy(s->epoch,epoch);strcpy(s->boot,boot_text);strcpy(s->control_generation,control);
 s->atlas=mmap(NULL,GP_STAGE_ATLAS_BYTES,PROT_READ,MAP_PRIVATE,fds[2],0);
 if(s->atlas==MAP_FAILED){s->atlas=NULL;return -errno;}
 if(fds[3]>=0){s->overlay=mmap(NULL,GP_STAGE_APP_BYTES,PROT_READ,MAP_PRIVATE,fds[3],0);if(s->overlay==MAP_FAILED){s->overlay=NULL;return -errno;}}
 if(gp_stage_stdio())return -EIO;
 s->enabled=1;return 0;
}
int gp_stage_command(struct gp_stage *s,const char *raw,size_t n,uint64_t now)
{
 struct object o;const char *t,*run,*instance,*epoch;struct gp_stage_tag tag;
 (void)now;
 if(!s || !s->enabled || s->stopping || !n || n+1u>GP_STAGE_LINE || object(raw,n,&o))return -EPROTO;
 t=text(&o,"t");run=text(&o,"run");instance=text(&o,"instance");epoch=text(&o,"own_epoch");
 if(!t || !run || !instance || !epoch || strcmp(run,s->run) || strcmp(instance,s->instance) || strcmp(epoch,s->epoch))return -EPROTO;
 if(!strcmp(t,"stop")){if(o.count!=4)return -EPROTO;s->stopping=1;s->reason="stop";return 0;}
 if(strcmp(t,"overlay") || o.count!=6 || number(&o,"ind_seq",&tag.seq) || tag.seq>GP_STAGE_MAX_SEQUENCE || kind(text(&o,"state"),&tag.state))return -EPROTO;
 if((!s->command_seen && tag.seq<=s->held.seq) || tag.seq<s->held.seq)return -ESTALE;
 if(s->command_seen && tag.seq==s->last_command.seq){if(tag.state!=s->last_command.state)return -EPROTO;return 0;}
 s->command_seen=1;s->last_command=s->held=tag;return 0;
}
int gp_stage_tick(struct gp_stage *s,uint64_t now)
{
 if(!s || !s->enabled)return 0;
 if(s->stopping)return -ECANCELED;
 if(now>=s->deadline){s->reason="deadline";s->stopping=1;return -ECANCELED;}
 if(!s->last_presented && now>=s->first_deadline){s->reason="presentation";s->stopping=1;return -ETIMEDOUT;}
 return 0;
}
int gp_stage_poll(struct gp_stage *s,uint64_t now)
{
 unsigned commands=0;
 int e=gp_stage_tick(s,now);if(e || !s || !s->enabled)return e;
 for(unsigned reads=0;reads<8u;++reads){ssize_t n;
  if(s->input_bytes==sizeof(s->input))return -EOVERFLOW;
  n=read(STDIN_FILENO,s->input+s->input_bytes,sizeof(s->input)-s->input_bytes);
  if(n<0){if(errno==EAGAIN || errno==EWOULDBLOCK)return 0;if(errno==EINTR)continue;return -errno;}
  if(!n)return -EPIPE;
  s->input_bytes+=(size_t)n;
  for(;;){char *line=memchr(s->input,'\n',s->input_bytes);size_t used;
   if(!line){if(s->input_bytes>=GP_STAGE_LINE)return -EOVERFLOW;break;}
   used=(size_t)(line-s->input)+1u;
   if(used>GP_STAGE_LINE || memchr(s->input,0,used))return -EPROTO;
   /* Sender owns pacing. Read-time tokens falsely reject a compliant backlog
    * after decode/fence/upload stalls. Bound receiver work and bytes instead. */
   if(++commands>GP_STAGE_COMMAND_BATCH)return -EOVERFLOW;
   e=gp_stage_command(s,s->input,used-1u,now);if(e)return e;
   memmove(s->input,s->input+used,s->input_bytes-used);s->input_bytes-=used;
   if(s->stopping)return -ECANCELED;
  }
 }
 return 0;
}
static int emit(struct gp_stage *s,const char *raw,int n)
{
 ssize_t written;
 if(n<=0 || n>(int)GP_STAGE_LINE)return -EOVERFLOW;
 written=write(STDOUT_FILENO,raw,(size_t)n);
 if(written!=n){s->output_error=1;return written<0?-errno:-EIO;}
 return 0;
}
int gp_stage_progress(struct gp_stage *s,struct gp_stage_tag tag,uint64_t pts,uint64_t presented,uint64_t now)
{
 char raw[GP_STAGE_LINE+1u];int changed,n;
 if(!s || !s->enabled)return 0;
 if(s->exited || !pts || pts>(uint64_t)INT64_MAX || pts>now || pts<=s->last_pts || now<s->last_output ||
    !presented || presented>GP_STAGE_MAX_SEQUENCE || presented<=s->last_presented || tag.seq>GP_STAGE_MAX_SEQUENCE || (unsigned)tag.state>=3u)return -EPROTO;
 s->last_pts=pts;s->last_presented=presented;
 changed=!s->pseq || tag.seq!=s->last_emitted.seq || tag.state!=s->last_emitted.state;
 if(!changed && now-s->last_output<125000000ull)return 0;
 if(s->pseq==GP_STAGE_MAX_SEQUENCE)return -EOVERFLOW;
 ++s->pseq;
 n=snprintf(raw,sizeof(raw),"{\"t\":\"progress\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\",\"pseq\":%"PRIu64",\"pts_ns\":%"PRIu64",\"presented\":%"PRIu64",\"ind_seq\":%"PRIu64",\"state\":\"%s\"}\n",s->run,s->instance,s->epoch,s->pseq,pts,presented,tag.seq,gp_stage_state(tag.state));
 if(emit(s,raw,n))return -EIO;
 s->last_output=now;s->last_emitted=tag;return 0;
}
int gp_stage_exit(struct gp_stage *s,const char *reason,int error,uint64_t presented)
{
 char raw[GP_STAGE_LINE+1u];int n,known=0;static const char *const reasons[]={"eos","stop","deadline","protocol","presentation","decode","gpu","io"};
 if(!s || !s->enabled || s->exited || error>0 || error<-4095 || presented>GP_STAGE_MAX_SEQUENCE)return -EINVAL;
 if(!reason)return -EINVAL;
 for(unsigned i=0;i<sizeof(reasons)/sizeof(reasons[0]);++i)if(!strcmp(reason,reasons[i]))known=1;
 if(!known)return -EINVAL;
 if((!strcmp(reason,"eos") || !strcmp(reason,"stop") || !strcmp(reason,"deadline")) && error)return -EINVAL;
 s->exited=1;
 n=snprintf(raw,sizeof(raw),"{\"t\":\"exit\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\",\"reason\":\"%s\",\"error\":%d,\"presented\":%"PRIu64"}\n",s->run,s->instance,s->epoch,reason,error,presented);
 return emit(s,raw,n);
}
int gp_stage_retired(struct gp_stage *s)
{
 char raw[GP_STAGE_LINE+1u];int n;
 if(!s || !s->enabled || !s->exited || s->retired || s->output_error)return -EINVAL;
 s->retired=1;
 n=snprintf(raw,sizeof(raw),"{\"t\":\"retired\",\"run\":\"%s\",\"instance\":\"%s\",\"own_epoch\":\"%s\",\"software_restored\":true}\n",s->run,s->instance,s->epoch);
 return emit(s,raw,n);
}
int gp_stage_close(struct gp_stage *s)
{
 int error=0;
 if(s->overlay && munmap(s->overlay,GP_STAGE_APP_BYTES))error=-errno;
 s->overlay=NULL;
 if(s->atlas && munmap(s->atlas,GP_STAGE_ATLAS_BYTES))error=-errno;
 s->atlas=NULL;
 int *fds[]={&s->config_fd,&s->video_fd,&s->atlas_fd,&s->overlay_fd};
 for(unsigned i=0;i<4;++i)if(*fds[i]>=0){int fd=*fds[i];*fds[i]=-1;if(close(fd))error=-errno;}
 return error;
}
