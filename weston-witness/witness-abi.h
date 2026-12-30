/* SPDX-License-Identifier: MIT */
#ifndef LUMENOS_WESTON_WITNESS_ABI_H
#define LUMENOS_WESTON_WITNESS_ABI_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <time.h>
#define LWW_ABI 2u
#define LWW_API "lumenos-weston14-witness-v2"
#define LWW_VIEWS 32u
#define LWW_CLIENTS 16u
#define LWW_CRTCS 32u
#define LWW_COOKIES 8u
#define LWW_PACKET 8192u
#define LWW_REQUIRED_FLAGS 7u /* upstream claims VSYNC|HW_CLOCK|HW_COMPLETION; NOT physical proof */
#define LWW_INVALID_FLAGS ((1u << 31) | (1u << 30))
enum lww_render_path { LWW_RENDERED = 1, LWW_FB_REUSED = 2, LWW_DIRECT_SCANOUT = 3 };
struct weston_compositor;
struct weston_output;
struct lww_identity {
        uint64_t client, starttime;
        uint32_t pid, uid, gid, reserved;
};
struct lww_view {
        uint64_t client;
        uint32_t surface, flags; /* bit0 visible; bit1 internal solid; bit2 unknown; bit3 full output */
        uint64_t commit_count, buffer_commit_count;
        uint32_t n_rects;
        int32_t x1, y1, x2, y2;
};
/* All-zero initialization is mandatory. No live view/surface/client pointers. */
struct lww_scene {
        uint32_t abi, valid, finished, output;
        uint64_t output_generation, serial, capture_ns, submit_ns, connection, scene_generation;
        uint8_t instance[16], boot[16];
        struct lww_identity compositor;
        char output_name[32];
        int32_t output_width, output_height;
        uint32_t views, clients, render_path;
        struct lww_view view[LWW_VIEWS];
        struct lww_identity mapped[LWW_CLIENTS]; /* any mapped client surface, including occluded/off-output */
};
struct lww_event {
        uint64_t presented_ns, msc;
        uint32_t sequence, flags;
        int32_t clock_id;
};
struct lww_api {
        uint32_t abi, scene_size;
        void (*capture)(struct weston_compositor *, struct weston_output *, struct lww_scene *, uint32_t render_path);
        void (*cancel)(struct weston_compositor *, const struct lww_scene *, const char *);
        void (*presented)(struct weston_compositor *, struct weston_output *, const struct lww_scene *, const struct lww_event *);
};
struct lww_commit_entry {
        uint32_t crtc;
        uintptr_t output, state; /* comparison only, never dereferenced by core */
        struct lww_scene scene;
};
struct lww_taken {
        void *device;
        struct lww_commit_entry entry;
};
__attribute__((visibility("hidden"))) bool lww_presentable(const struct lww_scene *, const struct lww_event *);
__attribute__((visibility("hidden"))) uint64_t lww_reserve(void *device, int fd, const struct lww_commit_entry *, size_t count);
__attribute__((visibility("hidden"))) bool lww_submitted(uint64_t token, uint64_t timestamp);
__attribute__((visibility("hidden"))) bool lww_take(uint64_t token, int fd, uint32_t crtc, struct lww_taken *);
__attribute__((visibility("hidden"))) void lww_cancel(uint64_t token);
__attribute__((visibility("hidden"))) void lww_device_destroy(void *device);
#ifdef LWW_TESTING
void lww_test_set_next(uint64_t next);
#endif
#endif
