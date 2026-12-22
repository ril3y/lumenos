/* Socket-activated, fixed-account PAM helper. No session, password change, shell,
 * account selection, file-write or command endpoint. Compile: cc ... -lpam.
 * Wire: E (account check), A<password>, P<root permit hex> TAB <password>.
 * Permits select a bounded independent lane; they NEVER skip password/PAM checks.
 */
#define _GNU_SOURCE
#include <security/pam_appl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/file.h>
#include <sys/random.h>
#include <signal.h>
#include <fcntl.h>
#include <stdint.h>
#include <time.h>
#include <pwd.h>
#include <shadow.h>
#include <unistd.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>

/* Boot-local, root-owned limiter shared by all socket-activated instances.
 * Persist the reservation BEFORE PAM. A crash cannot create a parallel oracle.
 * The file is protected from the web UID and disappears only on reboot. */
struct gate { uint64_t magic, failures, next; };
#define GATE_MAGIC UINT64_C(0x4c534155544831)
static int gate_write(int fd,const struct gate *g){
    const char *p=(const char *)g;size_t n=0;
    while(n<sizeof(*g)){
        ssize_t w=pwrite(fd,p+n,sizeof(*g)-n,(off_t)n);
        if(w<0&&errno==EINTR)continue;
        if(w<=0)return -1;
        n+=(size_t)w;
    }
    return ftruncate(fd,sizeof(*g))||fsync(fd)?-1:0;
}
static int lock_wait(int fd,int operation){
    while(flock(fd,operation)){
        if(errno==EINTR)continue;
        return -1;
    }
    return 0;
}
static uint64_t boot_seconds(void);
static int gate_begin(int fd,uint64_t now,struct gate *g){
    if(lock_wait(fd,LOCK_EX))return -1;
    if(now==UINT64_MAX)now=boot_seconds();
    struct stat s;if(fstat(fd,&s))return -1;
    if(s.st_size==0){g->magic=GATE_MAGIC;g->failures=0;g->next=0;}
    else if(s.st_size!=(off_t)sizeof(*g)||pread(fd,g,sizeof(*g),0)!=(ssize_t)sizeof(*g)||g->magic!=GATE_MAGIC||g->failures>6)return -1;
    if(g->next>now)return 1;
    g->next=now+1;
    return gate_write(fd,g);
}
static int gate_finish(int fd,uint64_t now,struct gate *g,int ok){
    g->failures=ok?0:(g->failures<6?g->failures+1:6);
    uint64_t delay=ok?0:UINT64_C(1)<<g->failures;
    if(delay>60)delay=60;
    g->next=now+delay;
    return gate_write(fd,g);
}
static uint64_t boot_seconds(void){
    struct timespec ts;if(clock_gettime(CLOCK_BOOTTIME,&ts))return 0;
    return (uint64_t)ts.tv_sec;
}
struct permit { uint64_t magic,until,epoch[7];unsigned char secret[32]; };
#define PERMIT_MAGIC UINT64_C(0x4c535045524d31)
static int private_state(const char *path){
    int fd=open(path,O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK,0600);
    struct stat s;
    if(fd<0)return -1;
    if(fstat(fd,&s)||!S_ISREG(s.st_mode)||s.st_uid!=0||s.st_nlink!=1||(s.st_mode&0777)!=0600){close(fd);return -1;}
    return fd;
}
static int permit_valid(int fd,uint64_t now,const uint64_t epoch[7],const unsigned char secret[32]){
    if(lock_wait(fd,LOCK_SH))return -1;
    if(now==UINT64_MAX)now=boot_seconds();
    struct permit p;int ok=pread(fd,&p,sizeof(p),0)==(ssize_t)sizeof(p)&&p.magic==PERMIT_MAGIC&&p.until>now&&!memcmp(p.epoch,epoch,sizeof(p.epoch));
    unsigned int difference=0;
    if(ok)for(size_t i=0;i<sizeof(p.secret);i++)difference|=p.secret[i]^secret[i];
    flock(fd,LOCK_UN);explicit_bzero(&p,sizeof(p));return ok&&!difference;
}
static int permit_issue(int fd,uint64_t now,const uint64_t epoch[7],unsigned char secret[32]){
    if(lock_wait(fd,LOCK_EX))return -1;
    if(now==UINT64_MAX)now=boot_seconds();
    struct permit p;
    if(pread(fd,&p,sizeof(p),0)!=(ssize_t)sizeof(p)||p.magic!=PERMIT_MAGIC||p.until<=now||memcmp(p.epoch,epoch,sizeof(p.epoch))){
        memset(&p,0,sizeof(p));p.magic=PERMIT_MAGIC;memcpy(p.epoch,epoch,sizeof(p.epoch));
        size_t n=0;
        while(n<sizeof(p.secret)){
            ssize_t got=getrandom(p.secret+n,sizeof(p.secret)-n,0);
            if(got<0&&errno==EINTR)continue;
            if(got<=0)return -1;
            n+=(size_t)got;
        }
    }
    p.until=now+86400;size_t n=0;
    while(n<sizeof(p)){
        ssize_t w=pwrite(fd,(const char *)&p+n,sizeof(p)-n,(off_t)n);
        if(w<0&&errno==EINTR)continue;
        if(w<=0)return -1;
        n+=(size_t)w;
    }
    if(ftruncate(fd,sizeof(p))||fsync(fd))return -1;
    memcpy(secret,p.secret,sizeof(p.secret));explicit_bzero(&p,sizeof(p));flock(fd,LOCK_UN);return 0;
}
static int unhex(char c){return c>='0'&&c<='9'?c-'0':c>='a'&&c<='f'?c-'a'+10:-1;}
static const char *password;
static int converse(int n, const struct pam_message **msg, struct pam_response **out, void *data) {
    (void)data;
    if(n<1||n>8)return PAM_CONV_ERR;
    struct pam_response *reply=calloc((size_t)n,sizeof(*reply));
    if(!reply)return PAM_BUF_ERR;
    for(int i=0;i<n;i++){
        switch(msg[i]->msg_style){
        case PAM_PROMPT_ECHO_OFF:
            if(!password)goto fail;
            reply[i].resp=strdup(password);if(!reply[i].resp)goto fail;break;
        case PAM_PROMPT_ECHO_ON:
            reply[i].resp=strdup("mirror");if(!reply[i].resp)goto fail;break;
        case PAM_TEXT_INFO:case PAM_ERROR_MSG:break;
        default:goto fail;
        }
    }
    *out=reply;return PAM_SUCCESS;
fail:
    for(int i=0;i<n;i++)if(reply[i].resp){explicit_bzero(reply[i].resp,strlen(reply[i].resp));free(reply[i].resp);}
    free(reply);return PAM_CONV_ERR;
}
int main(void){
    struct ucred peer; socklen_t plen=sizeof(peer);
    struct passwd *control=getpwnam("lumenos-control");
    if(geteuid()!=0||!control||control->pw_uid==0||getsockopt(0,SOL_SOCKET,SO_PEERCRED,&peer,&plen)||peer.uid!=control->pw_uid)return 1;
    signal(SIGALRM,SIG_DFL);alarm(10); /* Whole-helper deadline includes blocking file locks and PAM. */
    struct timeval timeout={10,0};setsockopt(0,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout));
    char line[330];size_t used=0;char c;
    while(used<sizeof(line)-1){ssize_t got=read(0,&c,1);if(got!=1)return 1;if(c=='\n')break;if(c=='\0'||c=='\r')return 1;line[used++]=c;}
    if(c!='\n'||used==0)return 1;
    line[used]='\0';
    if(!((line[0]=='E'&&used==1)||(line[0]=='A'&&used>1&&used<=257)||(line[0]=='P'&&used>66&&used<=322&&line[65]=='\t')))return 1;
    unsigned char presented[32]={0},issued[32]={0};int has_presented=line[0]=='P';
    if(has_presented)for(size_t i=0;i<sizeof(presented);i++){
        int a=unhex(line[1+i*2]),b=unhex(line[2+i*2]);if(a<0||b<0)return 1;
        presented[i]=(unsigned char)((a<<4)|b);
    }
    password=line[0]=='A'?line+1:line[0]=='P'?line+66:NULL;
    struct passwd *owner=getpwnam("mirror");
    if(!owner||owner->pw_uid==0)return 1;
    struct spwd *shadow=getspnam("mirror");
    int ok=shadow&&shadow->sp_pwdp&&shadow->sp_pwdp[0]&&shadow->sp_pwdp[0]!='!'&&shadow->sp_pwdp[0]!='*';
    struct stat before_sp,before_pw;
    if(stat("/etc/shadow",&before_sp)||stat("/etc/passwd",&before_pw))return 1;
    uint64_t epoch[7]={(uint64_t)before_sp.st_dev,(uint64_t)before_sp.st_ino,(uint64_t)before_sp.st_ctim.tv_sec,(uint64_t)before_sp.st_ctim.tv_nsec,(uint64_t)before_pw.st_ino,(uint64_t)before_pw.st_ctim.tv_sec,(uint64_t)before_pw.st_ctim.tv_nsec};
    int gate_fd=-1,permit_fd=-1;struct gate gate;
    if(password){
        permit_fd=private_state("/run/lumenos-control-auth/owner-permit");if(permit_fd<0)return 1;
        int priority=has_presented?permit_valid(permit_fd,UINT64_MAX,epoch,presented):0;
        if(priority<0)return 1;
        gate_fd=private_state(priority?"/run/lumenos-control-auth/owner-attempts":"/run/lumenos-control-auth/attempts");
        if(gate_fd<0)return 1;
        int ready=gate_begin(gate_fd,UINT64_MAX,&gate);
        if(ready<0)return 1;
        if(ready>0){puts("{\"ok\":false,\"retry_after\":60}");return 0;}
    }
    pam_handle_t *pamh=NULL;struct pam_conv conv={converse,NULL};
    int result=pam_start("lumenos-control","mirror",&conv,&pamh);
    if(result==PAM_SUCCESS&&password)result=pam_authenticate(pamh,PAM_SILENT|PAM_DISALLOW_NULL_AUTHTOK);
    if(result==PAM_SUCCESS)result=pam_acct_mgmt(pamh,PAM_SILENT|PAM_DISALLOW_NULL_AUTHTOK);
    ok=ok&&result==PAM_SUCCESS;
    const void *actual=NULL;
    if(pamh && (pam_get_item(pamh,PAM_USER,&actual)!=PAM_SUCCESS||!actual||strcmp(actual,"mirror")))ok=0;
    if(pamh)pam_end(pamh,result);
    struct stat sp,pw;
    if(stat("/etc/shadow",&sp)||stat("/etc/passwd",&pw))ok=0;
    if(ok && (sp.st_ino!=before_sp.st_ino||sp.st_ctim.tv_sec!=before_sp.st_ctim.tv_sec||sp.st_ctim.tv_nsec!=before_sp.st_ctim.tv_nsec||pw.st_ino!=before_pw.st_ino||pw.st_ctim.tv_sec!=before_pw.st_ctim.tv_sec||pw.st_ctim.tv_nsec!=before_pw.st_ctim.tv_nsec))ok=0;
    int internal_error=0;
    if(gate_fd>=0){internal_error=gate_finish(gate_fd,boot_seconds(),&gate,ok)!=0;close(gate_fd);}
    int have_permit=ok&&password;
    if(have_permit&&!internal_error)internal_error=permit_issue(permit_fd,UINT64_MAX,epoch,issued);
    if(permit_fd>=0)close(permit_fd);
    explicit_bzero(presented,sizeof(presented));explicit_bzero(line,sizeof(line));password=NULL;
    if(internal_error)return 1;
    if(!ok){puts("{\"ok\":false}");return 0;}
    /* Non-secret generation: any password/account metadata change expires sessions.
       Account policy is checked with PAM again on every session request. */
    printf("{\"ok\":true,\"epoch\":\"%lu-%lu-%ld-%ld-%lu-%ld-%ld\"",
      (unsigned long)sp.st_dev,(unsigned long)sp.st_ino,sp.st_ctim.tv_sec,sp.st_ctim.tv_nsec,
      (unsigned long)pw.st_ino,pw.st_ctim.tv_sec,pw.st_ctim.tv_nsec);
    if(have_permit){fputs(",\"ticket\":\"",stdout);for(size_t i=0;i<sizeof(issued);i++)printf("%02x",issued[i]);putchar('"');}
    explicit_bzero(issued,sizeof(issued));puts("}");
    return 0;
}
