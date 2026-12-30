/* SPDX-License-Identifier: MIT */
#ifndef GP_OVERLAY_H
#define GP_OVERLAY_H
#include <stdint.h>
#include <stddef.h>
#include "../qualified/include/le2d_transport.h"
struct lp_context;
struct gp_layer {uint32_t handle;uint64_t bytes;void *map;int cpu_prepared;};
struct gp_layers {struct gp_layer app,atlas;int attempted,ready;};
int gp_overlay_rotate(void *,size_t,const void *,uint32_t,uint32_t);
int gp_overlay_prepare(struct gp_layers *,struct lp_context *,const void *,size_t,const void *,size_t);
int gp_overlay_packet(uint32_t,uint32_t,int,unsigned,struct lt_packet *);
int gp_overlay_append(struct lt_packet *,uint32_t,uint32_t,int,unsigned);
int gp_overlay_cleanup(struct gp_layers *,struct lp_context *);
const struct lt_ops *gp_overlay_linux_ops(void);
#endif
