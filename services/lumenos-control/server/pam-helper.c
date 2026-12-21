/* Socket-activated, fixed-account PAM helper. No session, password change, shell,
 * account selection, file-write or command endpoint. Compile: cc ... -lpam.
 * Wire protocol: E\n (account check) or A<password>\n; JSON verdict only.
 */
#define _GNU_SOURCE
#include <security/pam_appl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <pwd.h>
#include <shadow.h>
#include <unistd.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>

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
    struct timeval timeout={10,0};setsockopt(0,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout));
    char line[260];size_t used=0;char c;
    while(used<sizeof(line)-1){ssize_t got=read(0,&c,1);if(got!=1)return 1;if(c=='\n')break;if(c=='\0'||c=='\r')return 1;line[used++]=c;}
    if(c!='\n'||used==0)return 1;
    line[used]='\0';
    if(!((line[0]=='E'&&used==1)||(line[0]=='A'&&used>1&&used<=257)))return 1;
    password=line[0]=='A'?line+1:NULL;
    struct passwd *owner=getpwnam("mirror");
    if(!owner||owner->pw_uid==0)return 1;
    struct spwd *shadow=getspnam("mirror");
    int ok=shadow&&shadow->sp_pwdp&&shadow->sp_pwdp[0]&&shadow->sp_pwdp[0]!='!'&&shadow->sp_pwdp[0]!='*';
    struct stat before_sp,before_pw;
    if(stat("/etc/shadow",&before_sp)||stat("/etc/passwd",&before_pw))return 1;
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
    explicit_bzero(line,sizeof(line));password=NULL;
    if(!ok){puts("{\"ok\":false}");return 0;}
    /* Non-secret generation: any password/account metadata change expires sessions.
       Account policy is checked with PAM again on every session request. */
    printf("{\"ok\":true,\"epoch\":\"%lu-%lu-%ld-%ld-%lu-%ld-%ld\"}\n",
      (unsigned long)sp.st_dev,(unsigned long)sp.st_ino,sp.st_ctim.tv_sec,sp.st_ctim.tv_nsec,
      (unsigned long)pw.st_ino,pw.st_ctim.tv_sec,pw.st_ctim.tv_nsec);
    return 0;
}
