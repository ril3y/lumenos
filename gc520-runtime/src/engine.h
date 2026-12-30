/* SPDX-License-Identifier: MIT */
#ifndef GP_ENGINE_H
#define GP_ENGINE_H
#include "lumenos-gc520.h"
#include "../qualified/native-decoded/native.h"
#include "overlay.h"
#define GP_SLOTS 2u
#define gp_context lumenos_gc520
enum gp_phase {GP_FREE,GP_WRITING,GP_READY,GP_CONSUMER};
struct gp_slot {struct lm_context owner;struct lm_result result;enum gp_phase phase;uint64_t generation,commits,releases;};
struct lumenos_gc520 {
 struct gp_slot slots[GP_SLOTS];struct lumenos_gc520_producer producer;
 struct ld_source source;struct lt_packet packet;uint64_t last_ns,last_pts;
 struct gp_layers layers;unsigned glyph;
 uint64_t pending_index,next_index,submissions,source_imports,source_releases;
 uint32_t pending_slot,render_opens,render_close_calls;
 int used,setup_complete,failed,error,quarantined,pending,acquire_attempted,cleanup_called,finish_called,render_fd,eos;
};
void gp_init(struct gp_context *,const struct lt_ops *,const struct lm_owner_ops[GP_SLOTS],const struct lumenos_gc520_producer *);
int gp_setup(struct gp_context *);int gp_prefetch(struct gp_context *,uint32_t,uint64_t);
int gp_draw(struct gp_context *,uint32_t);int gp_commit(struct gp_context *,uint32_t);
int gp_release(struct gp_context *,uint32_t,uint64_t);int gp_cleanup(struct gp_context *);
#endif
