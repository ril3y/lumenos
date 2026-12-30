/* SPDX-License-Identifier: MIT; private source-pinned DRM backend glue. */
#ifndef LUMENOS_WESTON14_BACKEND_HOOK_H
#define LUMENOS_WESTON14_BACKEND_HOOK_H
#include <libweston/plugin-registry.h>
#include "../lumenos-witness/witness-abi.h"
static inline const struct lww_api *
lww_get(struct weston_compositor *c)
{
 const struct lww_api *api=weston_plugin_api_get(c,LWW_API,sizeof(struct lww_api));
 return api&&api->abi==LWW_ABI&&api->scene_size==sizeof(struct lww_scene)&&api->capture&&api->cancel&&api->presented?api:NULL;
}
static inline void lww_drop_scene(struct drm_output_state *state,const char *reason)
{
 const struct lww_api *api;
 if(!state->witness.serial||state->witness.finished)return;
 api=lww_get(state->output->base.compositor);
 if(api)api->cancel(state->output->base.compositor,&state->witness,reason);
 state->witness.finished=1;
}
#endif
