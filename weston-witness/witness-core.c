/* SPDX-License-Identifier: MIT
 * Pure bounded event-cookie state. Single Weston event-loop thread only.
 * Kernel userdata is an odd integer token, never an allocated pointer. A late token
 * is a bounded lookup miss even after its registry slot has been reused.
 */
#include "witness-abi.h"
#include <limits.h>
#include <string.h>
__extension__ _Static_assert(sizeof(uintptr_t) == 8, "witness ABI requires a 64-bit userspace");
__extension__ _Static_assert(sizeof(struct lww_scene) <= 3072, "scene budget changed");
bool
lww_presentable(const struct lww_scene *s, const struct lww_event *e)
{
        return s->abi == LWW_ABI && s->valid == 1 && s->finished == 0 && s->serial > 0 &&
               s->capture_ns > 0 && s->submit_ns >= s->capture_ns &&
               e->clock_id == CLOCK_MONOTONIC && e->presented_ns >= s->submit_ns &&
               s->render_path >= LWW_RENDERED && s->render_path <= LWW_DIRECT_SCANOUT &&
               e->msc > 0 && (e->flags & LWW_REQUIRED_FLAGS) == LWW_REQUIRED_FLAGS &&
               !(e->flags & ~15u) && !(e->flags & LWW_INVALID_FLAGS) &&
               s->views > 0 && s->views <= LWW_VIEWS && s->clients <= LWW_CLIENTS;
}
#ifndef LWW_NO_COOKIE
struct cookie {
        uint64_t token;
        void *device;
        int fd;
        uint32_t count, remaining;
        bool submitted, seen[LWW_CRTCS];
        struct lww_commit_entry entry[LWW_CRTCS];
};
static struct cookie cookies[LWW_COOKIES];
static uint64_t next_token = 1;
static struct cookie *
find(uint64_t token)
{
        size_t i;
        if (!(token & 1u)) return NULL;
        for (i = 0; i < LWW_COOKIES; i++)
                if (cookies[i].token == token) return &cookies[i];
        return NULL;
}
uint64_t
lww_reserve(void *device, int fd, const struct lww_commit_entry *entries, size_t count)
{
        struct cookie *c = NULL;
        size_t i, j;
        if (!device || ((uintptr_t)device & 1u) || fd < 0 || !count || count > LWW_CRTCS ||
            !next_token || next_token > (UINTPTR_MAX >> 1)) return 0;
        for (i = 0; i < count; i++) {
                if (!entries[i].crtc || !entries[i].state || !entries[i].output) return 0;
                for (j = 0; j < i; j++)
                        if (entries[j].crtc == entries[i].crtc) return 0;
        }
        for (i = 0; i < LWW_COOKIES; i++)
                if (!cookies[i].token) { c = &cookies[i]; break; }
        if (!c) return 0; /* Never evict a live cookie. Upstream commit may continue without proof. */
        memset(c, 0, sizeof *c);
        c->token = (next_token++ << 1) | 1u;
        c->device = device; c->fd = fd; c->count = c->remaining = (uint32_t)count;
        memcpy(c->entry, entries, count * sizeof *entries);
        return c->token;
}
bool
lww_submitted(uint64_t token, uint64_t timestamp)
{
        struct cookie *c = find(token);
        size_t i;
        if (!c || c->submitted || !timestamp) return false;
        for (i = 0; i < c->count; i++)
                if (c->entry[i].scene.capture_ns > timestamp) return false;
        c->submitted = true;
        for (i = 0; i < c->count; i++) c->entry[i].scene.submit_ns = timestamp;
        return true;
}
bool
lww_take(uint64_t token, int fd, uint32_t crtc, struct lww_taken *out)
{
        struct cookie *c = find(token);
        size_t i;
        if (!out || !c || !c->submitted || fd != c->fd) return false;
        for (i = 0; i < c->count; i++) {
                if (c->entry[i].crtc != crtc) continue;
                if (c->seen[i]) return false;
                c->seen[i] = true;
                memset(out, 0, sizeof *out);
                out->device = c->device; out->entry = c->entry[i];
                if (--c->remaining == 0) memset(c, 0, sizeof *c);
                return true;
        }
        /* No guessed output/state. An unexpected CRTC cannot consume any expected event. */
        return false;
}
void lww_cancel(uint64_t token) { struct cookie *c = find(token); if (c) memset(c, 0, sizeof *c); }
void
lww_device_destroy(void *device)
{
        size_t i;
        for (i = 0; i < LWW_COOKIES; i++)
                if (cookies[i].device == device) memset(&cookies[i], 0, sizeof cookies[i]);
}
#ifdef LWW_TESTING
void lww_test_set_next(uint64_t next) { next_token = next; }
#endif
#endif
