/* Copyright 2026 the LumenOS authors. SPDX-License-Identifier: MIT */
#pragma once
#include <wpe/webkit.h>
#include <stdbool.h>
typedef struct CogAckBridge CogAckBridge;
/* Must run in post-exec main before constructing any WebKit object. */
bool cog_ack_prepare_early(void);
CogAckBridge *cog_ack_bridge_new(void);
bool cog_ack_bridge_attach(CogAckBridge *, WebKitWebView *);
void cog_ack_bridge_invalidate(CogAckBridge *);
bool cog_ack_bridge_matches_view(CogAckBridge *, WebKitWebView *);
void cog_ack_bridge_free(CogAckBridge *);
