/* SPDX-License-Identifier: MIT */
#include <unistd.h>
#include <string.h>
#define PREFIX "/opt/lumenos/gc520/0.1.0"
int main(int argc,char **argv)
{
 char *command[12]={PREFIX "/libexec/lumenos-gc520-player"};
 char *const environment[]={"PATH=/usr/bin:/bin","LANG=C","LC_ALL=C","HOME=/home/mirror","USER=mirror","LOGNAME=mirror","XDG_RUNTIME_DIR=/run/user/1000","WAYLAND_DISPLAY=wayland-lumenos","LD_LIBRARY_PATH=" PREFIX "/lib",NULL};
 if(getuid()!=1000u || geteuid()!=1000u)return 2;
 if(argc==3 && !strcmp(argv[1],"--file")){if(argv[2][0]!='/')return 2;}
 else if((argc!=8 && argc!=10) || strcmp(argv[1],"--stage-v1"))return 2;
 /* The real player checks every fd option and seal before native ownership. */
 for(int i=1;i<argc;++i)command[i]=argv[i];
 execve(command[0],command,environment);
 return 127;
}
