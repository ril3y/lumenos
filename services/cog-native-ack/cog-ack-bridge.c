/* Copyright 2026 the LumenOS authors. SPDX-License-Identifier: MIT */
#define _GNU_SOURCE
#include "cog-ack-bridge.h"
#include "ack-client.h"
#include "ack-script.h"
#include <sys/prctl.h>
#include <time.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
struct CogAckBridge {
    WebKitWebView *view;
    WebKitUserContentManager *manager;
    struct ack_client client;
    char navigation[33];
    guint timer;
    bool invalid, started, finished, first_policy, initial_uri_seen, armed;
};
static CogAckBridge *early_bridge;
static int64_t now_ns(void) {
    struct timespec t;
    if(clock_gettime(CLOCK_MONOTONIC,&t)) return -1;
    return (int64_t)t.tv_sec*INT64_C(1000000000)+t.tv_nsec;
}
struct initial_exchange { CogAckBridge *bridge; GMainLoop *loop; };
static gboolean initial_exchange_tick(struct initial_exchange *exchange) {
    CogAckBridge *b=exchange->bridge;
    int64_t now=now_ns();
    if(now<0 || !ack_client_pump(&b->client,now) || b->client.phase==ACK_READY) {
        g_main_loop_quit(exchange->loop);
        return G_SOURCE_REMOVE;
    }
    return G_SOURCE_CONTINUE;
}
bool cog_ack_prepare_early(void) {
    /* Inspector/subprocess/image restrictions still require actual-image gates.
     * These checks do not elevate a CLI caller to a registered renderer. */
    if(g_getenv("WEBKIT_INSPECTOR_SERVER") || g_getenv("WEBKIT_INSPECTOR_HTTP_SERVER") ||
       g_getenv("COG_MODULEDIR")) return false;
    if(early_bridge || prctl(PR_SET_DUMPABLE,0,0,0,0)!=0 || prctl(PR_GET_DUMPABLE,0,0,0,0)!=0) return false;
    CogAckBridge *b=g_new0(CogAckBridge,1); b->client.fd=-1;
    if(!ack_random(b->navigation) || !ack_client_start(&b->client,now_ns()) ||
       (fcntl(b->client.fd,F_GETFD)&FD_CLOEXEC)==0) { cog_ack_bridge_free(b); return false; }
    /* Complete the bounded asynchronous handshake before constructing WebKit.
     * No renderer exists yet; every socket operation remains nonblocking. */
    struct initial_exchange exchange={b,g_main_loop_new(NULL,FALSE)};
    g_timeout_add(5,(GSourceFunc)initial_exchange_tick,&exchange);
    g_main_loop_run(exchange.loop);
    g_main_loop_unref(exchange.loop);
    if(b->client.phase!=ACK_READY) { cog_ack_bridge_free(b); return false; }
    early_bridge=b;
    return true;
}
void cog_ack_bridge_invalidate(CogAckBridge *b) {
    if(!b || b->invalid) return;
    b->invalid=true; b->armed=false; b->navigation[0]=0;
    ack_client_close(&b->client);
    /* No reconnect/reinjection until the managed Cog process restarts. */
}
static bool uri_ok(CogAckBridge *b) {
    return !g_strcmp0(webkit_web_view_get_uri(b->view),ACK_PRODUCTION_URI);
}
static void receipt(WebKitUserContentManager *manager G_GNUC_UNUSED,JSCValue *value,CogAckBridge *b) {
    if(b->invalid || !b->armed || !b->finished || !uri_ok(b) || b->client.phase!=ACK_READY) return;
    /* Size is queried BEFORE requesting the data pointer or making a copy. */
    if(!jsc_value_is_array_buffer(value)) { cog_ack_bridge_invalidate(b); return; }
    gsize n=jsc_value_array_buffer_get_size(value);
    if(n<=32 || n>32+ACK_BODY_MAX) { cog_ack_bridge_invalidate(b); return; }
    gsize actual=0; const char *bytes=jsc_value_array_buffer_get_data(value,&actual);
    if(!bytes || actual!=n || memcmp(bytes,b->navigation,32) ||
       !ack_client_submit(&b->client,b->navigation,bytes+32,n-32,now_ns())) cog_ack_bridge_invalidate(b);
}
static void uri_changed(WebKitWebView *view G_GNUC_UNUSED,GParamSpec *pspec G_GNUC_UNUSED,CogAckBridge *b) {
    /* Initial URI notification may precede LOAD_STARTED. No subsequent URI
     * notification is accepted, including same-document history/hash changes. */
    if(b->initial_uri_seen || b->finished || !uri_ok(b)) cog_ack_bridge_invalidate(b);
    else b->initial_uri_seen=true;
}
static void load_changed(WebKitWebView *view G_GNUC_UNUSED,WebKitLoadEvent event,CogAckBridge *b) {
    if(b->invalid) return;
    if(event==WEBKIT_LOAD_STARTED) {
        if(b->started) cog_ack_bridge_invalidate(b);
        else b->started=true;
    } else if(event==WEBKIT_LOAD_REDIRECTED) cog_ack_bridge_invalidate(b);
    else if(event==WEBKIT_LOAD_FINISHED) {
        if(!b->started || !uri_ok(b)) cog_ack_bridge_invalidate(b);
        else b->finished=true;
    }
}
static gboolean load_failed(WebKitWebView *view G_GNUC_UNUSED,WebKitLoadEvent event G_GNUC_UNUSED,
                            const gchar *uri G_GNUC_UNUSED,GError *error G_GNUC_UNUSED,CogAckBridge *b) {
    cog_ack_bridge_invalidate(b); return FALSE;
}
static void terminated(WebKitWebView *view G_GNUC_UNUSED,WebKitWebProcessTerminationReason reason G_GNUC_UNUSED,CogAckBridge *b) { cog_ack_bridge_invalidate(b); }
static gboolean policy(WebKitWebView *view G_GNUC_UNUSED,WebKitPolicyDecision *decision,WebKitPolicyDecisionType type,CogAckBridge *b) {
    if(type==WEBKIT_POLICY_DECISION_TYPE_NAVIGATION_ACTION) {
        WebKitNavigationAction *action=webkit_navigation_policy_decision_get_navigation_action(WEBKIT_NAVIGATION_POLICY_DECISION(decision));
        const char *uri=webkit_uri_request_get_uri(webkit_navigation_action_get_request(action));
        if(!b->invalid && !b->first_policy && !g_strcmp0(uri,ACK_PRODUCTION_URI)) { b->first_policy=true; return FALSE; }
        cog_ack_bridge_invalidate(b); webkit_policy_decision_ignore(decision); return TRUE;
    }
    if(type==WEBKIT_POLICY_DECISION_TYPE_NEW_WINDOW_ACTION) {
        cog_ack_bridge_invalidate(b); webkit_policy_decision_ignore(decision); return TRUE;
    }
    if(b->invalid) { webkit_policy_decision_ignore(decision); return TRUE; }
    return FALSE;
}
static WebKitWebView *popup(WebKitWebView *view G_GNUC_UNUSED,WebKitNavigationAction *action G_GNUC_UNUSED,CogAckBridge *b) { cog_ack_bridge_invalidate(b); return NULL; }
static gboolean tick(CogAckBridge *b) {
    if(b->invalid) { b->timer=0; return G_SOURCE_REMOVE; }
    int64_t now=now_ns();
    if(now<0 || !ack_client_pump(&b->client,now)) { cog_ack_bridge_invalidate(b); b->timer=0; return G_SOURCE_REMOVE; }
    if(!b->armed && b->finished && uri_ok(b) && b->client.phase==ACK_READY) {
        b->armed=true;
        /* This merely opens a transport after two new animation callbacks.
         * It is NOT Wayland presentation proof, nor epoch/commit correlation. */
        const char *script="globalThis.__lumenosReceiptReady?.()";
        webkit_web_view_evaluate_javascript(b->view,script,-1,ACK_WORLD,NULL,NULL,NULL,NULL);
    }
    return G_SOURCE_CONTINUE;
}
CogAckBridge *cog_ack_bridge_new(void) {
    if(prctl(PR_GET_DUMPABLE,0,0,0,0)!=0 || !early_bridge) return NULL;
    return g_steal_pointer(&early_bridge);
}
bool cog_ack_bridge_attach(CogAckBridge *b,WebKitWebView *view) {
    if(!b || b->invalid || b->view || webkit_settings_get_enable_developer_extras(webkit_web_view_get_settings(view))) return false;
    b->view=g_object_ref(view); b->manager=g_object_ref(webkit_web_view_get_user_content_manager(view));
    /* Native-generated navigation binding is public but immutable in this
     * isolated document script. Never relabel a queued old callback. */
    char *source=g_strdup_printf(ACK_SCRIPT_TEMPLATE,
      ACK_PRODUCTION_URI,b->navigation,ACK_PRODUCTION_URI,ACK_HANDLER);
    const char *allow[]={ACK_PRODUCTION_URI,NULL};
    WebKitUserScript *script=webkit_user_script_new_for_world(source,WEBKIT_USER_CONTENT_INJECT_TOP_FRAME,WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_START,ACK_WORLD,allow,NULL);
    g_free(source);
    g_signal_connect(b->manager,"script-message-received::" ACK_HANDLER,G_CALLBACK(receipt),b);
    if(!webkit_user_content_manager_register_script_message_handler(b->manager,ACK_HANDLER,ACK_WORLD)) { webkit_user_script_unref(script); return false; }
    webkit_user_content_manager_add_script(b->manager,script); webkit_user_script_unref(script);
    g_signal_connect(view,"notify::uri",G_CALLBACK(uri_changed),b);
    g_signal_connect(view,"load-changed",G_CALLBACK(load_changed),b);
    g_signal_connect(view,"load-failed",G_CALLBACK(load_failed),b);
    g_signal_connect(view,"web-process-terminated",G_CALLBACK(terminated),b);
    g_signal_connect(view,"decide-policy",G_CALLBACK(policy),b);
    g_signal_connect(view,"create",G_CALLBACK(popup),b);
    b->timer=g_timeout_add(10,(GSourceFunc)tick,b);
    return true;
}
bool cog_ack_bridge_matches_view(CogAckBridge *b,WebKitWebView *view) { return b && b->view==view; }
void cog_ack_bridge_free(CogAckBridge *b) {
    if(!b) return;
    cog_ack_bridge_invalidate(b);
    if(b->timer) g_source_remove(b->timer);
    if(b->view) g_signal_handlers_disconnect_by_data(b->view,b);
    if(b->manager) {
        g_signal_handlers_disconnect_by_data(b->manager,b);
        webkit_user_content_manager_unregister_script_message_handler(b->manager,ACK_HANDLER,ACK_WORLD);
    }
    g_clear_object(&b->manager);
    g_clear_object(&b->view);
    g_free(b);
}
