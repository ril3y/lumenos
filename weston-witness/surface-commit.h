/* SPDX-License-Identifier: MIT; private source-pinned applied-state hook. */
#ifndef LUMENOS_WESTON_SURFACE_COMMIT_H
#define LUMENOS_WESTON_SURFACE_COMMIT_H
#include <stdbool.h>
#include <stdint.h>
/* Called only at weston_surface_commit_state's applied commit_signal point,
 * including synchronized subsurfaces. DIRTY_BUFFER includes NULL detachment;
 * this is not a count of merely queued wl_surface.commit requests. */
static inline void
lww_surface_committed(struct weston_surface *surface, bool buffer_state)
{
 if (surface->witness_commit_overflow) return;
 if (surface->witness_commit_count == UINT64_MAX ||
     (buffer_state && surface->witness_buffer_commit_count == UINT64_MAX)) {
  surface->witness_commit_overflow = true;
  return;
 }
 surface->witness_commit_count++;
 if (buffer_state) surface->witness_buffer_commit_count++;
}
#endif
