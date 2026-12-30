/* SPDX-License-Identifier: MIT */
#ifndef GP_STAGE_H
#define GP_STAGE_H
#include <stdint.h>
#include <stddef.h>
#define GP_STAGE_LINE 512u
#define GP_STAGE_BUFFER 4096u
#define GP_STAGE_COMMAND_BATCH 64u
#define GP_STAGE_APP_BYTES (1080u*1920u*4u)
#define GP_STAGE_PLANE_BYTES (1080u*84u*4u)
#define GP_STAGE_ATLAS_BYTES (3u*GP_STAGE_PLANE_BYTES)
#define GP_STAGE_MAX_SEQUENCE 9007199254740991ull
enum gp_stage_kind {GP_STAGE_NONE,GP_STAGE_LISTENING,GP_STAGE_RECORDING};
struct gp_stage_tag {uint64_t seq;enum gp_stage_kind state;};
struct gp_stage {
 char run[37],instance[17],epoch[33],boot[37],control_generation[33];
 struct gp_stage_tag held,last_command,last_emitted;
 uint64_t first_deadline,deadline,pseq,last_pts,last_presented,last_output;
 int enabled,command_seen,stopping,exited,retired,output_error;
 int config_fd,video_fd,atlas_fd,overlay_fd;
 void *atlas,*overlay;
 char input[GP_STAGE_BUFFER];size_t input_bytes;
 const char *reason;
};
int gp_stage_arguments(int,char **,int[4]);
int gp_stage_stdio(void);
int gp_stage_open(struct gp_stage *,const int[4],uint64_t);
int gp_stage_command(struct gp_stage *,const char *,size_t,uint64_t);
int gp_stage_tick(struct gp_stage *,uint64_t);
int gp_stage_poll(struct gp_stage *,uint64_t);
int gp_stage_progress(struct gp_stage *,struct gp_stage_tag,uint64_t,uint64_t,uint64_t);
int gp_stage_exit(struct gp_stage *,const char *,int,uint64_t);
int gp_stage_retired(struct gp_stage *);
int gp_stage_close(struct gp_stage *);
const char *gp_stage_state(enum gp_stage_kind);
#endif
