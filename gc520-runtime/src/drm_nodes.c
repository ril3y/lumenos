/* SPDX-License-Identifier: MIT */
#define _XOPEN_SOURCE 700
#include "drm_nodes.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
static int path_join(char *out,size_t cap,const char *a,const char *b)
{
 int n=snprintf(out,cap,"%s/%s",a,b);
 return n<0 || (size_t)n>=cap ? -ENAMETOOLONG : 0;
}
static int index_for(const char *name,enum gp_drm_role role,unsigned *index)
{
 const char *prefix=role==GP_DRM_LCDIF?"card":"renderD";
 size_t size=strlen(prefix);unsigned value=0;
 if(strncmp(name,prefix,size) || !name[size])return 0;
 for(const char *s=name+size;*s;++s){
  if(*s<'0'||*s>'9'||value>255u)return 0;
  value=value*10u+(unsigned)(*s-'0');
 }
 if(role==GP_DRM_LCDIF ? value>=64u : (value<128u || value>=256u))return 0;
 {char canonical[32];int n=snprintf(canonical,sizeof(canonical),"%s%u",prefix,value);
  if(n<0||(size_t)n>=sizeof(canonical)||strcmp(canonical,name))return 0;}
 *index=value;return 1;
}
static int matching_device(const char *node,enum gp_drm_role role)
{
 char path[PATH_MAX],driver[PATH_MAX],device[PATH_MAX];const char *name;int e;
 e=path_join(path,sizeof(path),node,"device/driver");if(e)return e;
 if(!realpath(path,driver))return -errno;
 name=strrchr(driver,'/');if(!name)return -ENODEV;++name;
 if(role==GP_DRM_RENDER)return !strcmp(name,"etnaviv");
 if(strcmp(name,"mxsfb") && strcmp(name,"mxsfb-drm"))return 0;
 e=path_join(path,sizeof(path),node,"device");if(e)return e;
 if(!realpath(path,device))return -errno;
 name=strrchr(device,'/');return name && !strcmp(name+1,"32e00000.lcdif");
}
int gp_drm_select_at(const char *sys_drm,const char *dev_dri,enum gp_drm_role role,char *out,size_t cap)
{
 DIR *dir;struct dirent *entry;unsigned count=0,seen=0,index=0;int e=0;
 char node[PATH_MAX],selected[PATH_MAX]={0};
 if(!sys_drm||!dev_dri||!out||!cap||(role!=GP_DRM_LCDIF&&role!=GP_DRM_RENDER))return -EINVAL;
 out[0]=0;dir=opendir(sys_drm);if(!dir)return -errno;
 for(;;){
  errno=0;entry=readdir(dir);if(!entry){if(errno)e=-errno;break;}
  if(++seen>512u){e=-E2BIG;break;}
  if(!index_for(entry->d_name,role,&index))continue;
  e=path_join(node,sizeof(node),sys_drm,entry->d_name);if(e)break;
  e=matching_device(node,role);if(e<0)break;if(!e)continue;
  e=path_join(selected,sizeof(selected),dev_dri,entry->d_name);if(e)break;
  if(++count>1u){e=-ENODEV;break;}
 }
 if(closedir(dir) && e>=0)e=-errno;
 if(e<0)return e;
 if(count!=1u)return -ENODEV;
 if(role==GP_DRM_LCDIF){
  char link[PATH_MAX],resolved[PATH_MAX],expected[PATH_MAX];
  e=path_join(link,sizeof(link),dev_dri,"by-path/platform-32e00000.lcdif-card");if(e)return e;
  if(!realpath(link,resolved))return -errno;
  if(!realpath(selected,expected))return -errno;
  if(strcmp(resolved,expected))return -ENODEV;
 }
 if(strlen(selected)>=cap)return -ENAMETOOLONG;
 memcpy(out,selected,strlen(selected)+1u);return 0;
}
int gp_drm_check_fd(int fd,enum gp_drm_role role)
{
 struct stat st;char node[PATH_MAX];int n,e;unsigned index;
 if(role!=GP_DRM_LCDIF&&role!=GP_DRM_RENDER)return -EINVAL;
 if(fstat(fd,&st))return -errno;
 if(!S_ISCHR(st.st_mode)||major(st.st_rdev)!=226u)return -ENODEV;
 index=(unsigned)minor(st.st_rdev);
 if(role==GP_DRM_LCDIF ? index>=64u : (index<128u||index>=256u))return -ENODEV;
 n=snprintf(node,sizeof(node),"/sys/dev/char/226:%u",index);
 if(n<0||(size_t)n>=sizeof(node))return -ENAMETOOLONG;
 e=matching_device(node,role);return e==1?0:(e<0?e:-ENODEV);
}
int gp_drm_open(enum gp_drm_role role)
{
 char path[PATH_MAX];struct stat before,after;int fd,e;unsigned index;const char *name;
 e=gp_drm_select_at("/sys/class/drm","/dev/dri",role,path,sizeof(path));if(e)return e;
 if(lstat(path,&before))return -errno;
 name=strrchr(path,'/');
 if(!name||!index_for(name+1,role,&index)||!S_ISCHR(before.st_mode)||before.st_uid!=0||
    major(before.st_rdev)!=226u||minor(before.st_rdev)!=index)return -ENODEV;
 fd=open(path,O_RDWR|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);if(fd<0)return -errno;
 if(fstat(fd,&after))e=-errno;
 else if(before.st_dev!=after.st_dev||before.st_ino!=after.st_ino||before.st_rdev!=after.st_rdev)e=-ENODEV;
 else e=gp_drm_check_fd(fd,role);
 if(e){(void)close(fd);return e;}
 return fd;
}
