/* SPDX-License-Identifier: MIT */
#ifndef LUMENOS_GC520_H
#define LUMENOS_GC520_H
#include <stdint.h>
#include <stddef.h>
#define LUMENOS_GC520_ABI 1u
#define LUMENOS_GC520_VERSION "0.1.0"
#define LUMENOS_GC520_EOS 1
#if defined(__GNUC__)
#define GC520_PUBLIC __attribute__((visibility("default")))
#else
#define GC520_PUBLIC
#endif
#ifdef __cplusplus
extern "C" {
#endif
struct lumenos_gc520_source {
    uint64_t generation,fd_bytes,memory_offset,memory_bytes,offset[2];
    uint64_t modifier,storage_device,storage_inode;
    uint32_t fourcc,width,height,pitch[2],plane_count,memory_count;
    uint32_t crop_x,crop_y,crop_width,crop_height;
    int fd,dmabuf,producer_complete,lease_held,explicit_colorimetry,bt601_limited;
    int progressive,square_pixels,linear_caps;
};
/* pull:EAGAIN/EOS guarantee no acquired sample/fd/lease. Other partial errors
 * are followed by idempotent release. release never runs on uncertain GPU work. */
struct lumenos_gc520_producer {
 void *user;
 int (*pull)(void *,uint64_t,struct lumenos_gc520_source *,uint64_t *,uint64_t *);
 int (*release)(void *);
 int (*finish)(void *,int require_eos);
};
struct lumenos_gc520;
struct lumenos_gc520_buffer {int fd;uint32_t width,height,pitch,offset,fourcc;uint64_t modifier,bytes;};
GC520_PUBLIC struct lumenos_gc520 *lumenos_gc520_new(const struct lumenos_gc520_producer *);
GC520_PUBLIC struct lumenos_gc520 *lumenos_gc520_new_stage(const struct lumenos_gc520_producer *);
GC520_PUBLIC int lumenos_gc520_setup(struct lumenos_gc520 *);
/* Engineering stage-v1 extension. Static premultiplied layers are uploaded
 * once; video and scanout remain DMA-backed. Not hardware qualification. */
GC520_PUBLIC int lumenos_gc520_layers(struct lumenos_gc520 *,const void *,size_t,const void *,size_t);
GC520_PUBLIC int lumenos_gc520_indicator(struct lumenos_gc520 *,unsigned);
GC520_PUBLIC int lumenos_gc520_prepare(struct lumenos_gc520 *,uint32_t slot);
GC520_PUBLIC int lumenos_gc520_draw(struct lumenos_gc520 *,uint32_t slot);
GC520_PUBLIC int lumenos_gc520_consume(struct lumenos_gc520 *,uint32_t slot,uint64_t *generation);
GC520_PUBLIC int lumenos_gc520_release(struct lumenos_gc520 *,uint32_t slot,uint64_t generation);
GC520_PUBLIC int lumenos_gc520_buffer(const struct lumenos_gc520 *,uint32_t,struct lumenos_gc520_buffer *);
GC520_PUBLIC int lumenos_gc520_uncertain(const struct lumenos_gc520 *);
/* close frees context ONLY on success. EBUSY/error retains all state. */
GC520_PUBLIC int lumenos_gc520_close(struct lumenos_gc520 *);
#ifdef __cplusplus
}
#endif
#endif
