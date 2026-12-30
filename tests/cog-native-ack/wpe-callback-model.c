/* Real WPE2 headers/JSC API, synthetic callback lifecycle only. This does not
 * instantiate a WebView, exercise WebKit IPC/worlds or prove presentation. */
#include <assert.h>
#include <stdio.h>
#include <sys/socket.h>
#include "../../services/cog-native-ack/cog-ack-bridge.c"
static const char *current_uri=ACK_PRODUCTION_URI;
static unsigned reads, evaluations, ignored, tests;
#define CHECK(x) do { tests++; assert(x); } while(0)
const gchar *__wrap_webkit_web_view_get_uri(WebKitWebView *view G_GNUC_UNUSED) {return current_uri;}
gpointer __real_jsc_value_array_buffer_get_data(JSCValue *,gsize *);
gpointer __wrap_jsc_value_array_buffer_get_data(JSCValue *value,gsize *n) {reads++;return __real_jsc_value_array_buffer_get_data(value,n);}
void __wrap_webkit_web_view_evaluate_javascript(WebKitWebView *v G_GNUC_UNUSED,const char *script,gssize len G_GNUC_UNUSED,const char *world,const char *uri G_GNUC_UNUSED,GCancellable *cancel G_GNUC_UNUSED,GAsyncReadyCallback callback G_GNUC_UNUSED,gpointer user G_GNUC_UNUSED) {
    CHECK(!strcmp(script,"globalThis.__lumenosReceiptReady?.()"));CHECK(!strcmp(world,ACK_WORLD));evaluations++;
}
void __wrap_webkit_policy_decision_ignore(WebKitPolicyDecision *p G_GNUC_UNUSED) {ignored++;}
static int simulated_dumpable, simulated_set_result, start_calls, prepared_peer=-1;
int __wrap_prctl(int operation,...) {
    if(operation==PR_SET_DUMPABLE) return simulated_set_result;
    CHECK(operation==PR_GET_DUMPABLE);return simulated_dumpable;
}
bool __wrap_ack_client_start(struct ack_client *client,int64_t now) {
    start_calls++;int pair[2];CHECK(socketpair(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0,pair)==0);
    memset(client,0,sizeof *client);client->fd=pair[0];prepared_peer=pair[1];client->phase=ACK_READY;client->began=now;
    return true;
}
WebKitNavigationAction *__wrap_webkit_navigation_policy_decision_get_navigation_action(WebKitNavigationPolicyDecision *decision G_GNUC_UNUSED) {return (WebKitNavigationAction*)1;}
WebKitURIRequest *__wrap_webkit_navigation_action_get_request(WebKitNavigationAction *action G_GNUC_UNUSED) {return (WebKitURIRequest*)1;}
const gchar *__wrap_webkit_uri_request_get_uri(WebKitURIRequest *request G_GNUC_UNUSED) {return current_uri;}
static void prepare_early_model(void) {
    g_unsetenv("COG_MODULEDIR");g_unsetenv("WEBKIT_INSPECTOR_SERVER");g_unsetenv("WEBKIT_INSPECTOR_HTTP_SERVER");
    simulated_set_result=-1;CHECK(!cog_ack_prepare_early());CHECK(start_calls==0);
    simulated_set_result=0;simulated_dumpable=1;
    bool result=cog_ack_prepare_early();
    if(early_bridge)cog_ack_bridge_free(g_steal_pointer(&early_bridge));
    if(prepared_peer>=0){close(prepared_peer);prepared_peer=-1;}
    CHECK(!result);CHECK(start_calls==0);
    simulated_dumpable=0;CHECK(cog_ack_prepare_early());CHECK(start_calls==1);
    CogAckBridge *prepared=cog_ack_bridge_new();CHECK(prepared!=NULL);CHECK(early_bridge==NULL);
    cog_ack_bridge_free(prepared);close(prepared_peer);prepared_peer=-1;
}
static CogAckBridge fresh(void) {
    CogAckBridge b={0};b.client.fd=-1;strcpy(b.navigation,"0123456789abcdef0123456789abcdef");
    b.client.phase=ACK_READY;b.client.began=0;strcpy(b.client.bridge,b.navigation);
    strcpy(b.client.challenge.boot,"01234567-89ab-cdef-0123-456789abcdef");
    strcpy(b.client.challenge.nonce,b.navigation);strcpy(b.client.challenge.control_generation,b.navigation);strcpy(b.client.challenge.launch_generation,b.navigation);
    current_uri=ACK_PRODUCTION_URI;return b;
}
static JSCValue *buffer(JSCContext *context,const char *text) {
    char *script=g_strdup_printf("new Uint8Array([...'%s'].map(c=>c.charCodeAt(0))).buffer",text);
    JSCValue *value=jsc_context_evaluate(context,script,-1);g_free(script);CHECK(!jsc_context_get_exception(context));return value;
}
int main(void) {
    CogAckBridge b=fresh();uri_changed(NULL,NULL,&b);CHECK(!b.invalid);
    load_changed(NULL,WEBKIT_LOAD_STARTED,&b);CHECK(b.started&&!b.invalid);
    load_changed(NULL,WEBKIT_LOAD_FINISHED,&b);CHECK(b.finished&&!b.invalid);
    uri_changed(NULL,NULL,&b);CHECK(b.invalid);CHECK(!b.navigation[0]);CHECK(b.client.fd==-1);
    b=fresh();uri_changed(NULL,NULL,&b);uri_changed(NULL,NULL,&b);CHECK(b.invalid);
    b=fresh();load_changed(NULL,WEBKIT_LOAD_STARTED,&b);load_changed(NULL,WEBKIT_LOAD_STARTED,&b);CHECK(b.invalid);
    b=fresh();load_changed(NULL,WEBKIT_LOAD_REDIRECTED,&b);CHECK(b.invalid);
    b=fresh();current_uri=ACK_PRODUCTION_URI "#history";uri_changed(NULL,NULL,&b);CHECK(b.invalid);current_uri=ACK_PRODUCTION_URI;uri_changed(NULL,NULL,&b);CHECK(b.invalid);
    b=fresh();CHECK(!load_failed(NULL,WEBKIT_LOAD_STARTED,NULL,NULL,&b));CHECK(b.invalid);
    b=fresh();terminated(NULL,WEBKIT_WEB_PROCESS_CRASHED,&b);CHECK(b.invalid);
    b=fresh();CHECK(policy(NULL,NULL,WEBKIT_POLICY_DECISION_TYPE_NAVIGATION_ACTION,&b)==FALSE);CHECK(b.first_policy&&!b.invalid);
    CHECK(policy(NULL,NULL,WEBKIT_POLICY_DECISION_TYPE_NAVIGATION_ACTION,&b));CHECK(b.invalid&&ignored==1);
    b=fresh();current_uri="https://example.invalid/";CHECK(policy(NULL,NULL,WEBKIT_POLICY_DECISION_TYPE_NAVIGATION_ACTION,&b));CHECK(b.invalid&&ignored==2);
    b=fresh();CHECK(policy(NULL,NULL,WEBKIT_POLICY_DECISION_TYPE_NEW_WINDOW_ACTION,&b));CHECK(b.invalid&&ignored==3);
    b=fresh();CHECK(popup(NULL,NULL,&b)==NULL);CHECK(b.invalid);
    int pair[2];CHECK(socketpair(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0,pair)==0);
    b=fresh();b.client.fd=pair[0];b.client.began=now_ns();
    struct initial_exchange exchange={&b,g_main_loop_new(NULL,FALSE)};
    CHECK(initial_exchange_tick(&exchange)==G_SOURCE_REMOVE);CHECK(b.client.phase==ACK_READY);
    ack_client_close(&b.client);close(pair[1]);g_main_loop_unref(exchange.loop);
    CHECK(socketpair(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0,pair)==0);
    b=fresh();b.client.fd=pair[0];b.client.phase=ACK_CHALLENGE;b.client.began=now_ns()-ACK_DEADLINE_NS;
    exchange=(struct initial_exchange){&b,g_main_loop_new(NULL,FALSE)};
    CHECK(initial_exchange_tick(&exchange)==G_SOURCE_REMOVE);CHECK(b.client.phase==ACK_CLOSED&&b.client.fd==-1);
    close(pair[1]);g_main_loop_unref(exchange.loop);
    b=fresh();b.invalid=true;b.timer=123;CHECK(tick(&b)==G_SOURCE_REMOVE);CHECK(b.timer==0);
    CHECK(socketpair(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0,pair)==0);
    b=fresh();b.client.fd=pair[0];b.client.began=now_ns();
    CHECK(tick(&b)==G_SOURCE_CONTINUE);CHECK(!b.armed&&evaluations==0);
    b.finished=true;CHECK(tick(&b)==G_SOURCE_CONTINUE);CHECK(b.armed&&evaluations==1);
    ack_client_close(&b.client);close(pair[1]);
    JSCContext *context=jsc_context_new();
    const char *json="{\"indicator_seq\":1,\"voice_seq\":2,\"indicator\":\"shown\",\"voice\":\"hidden\"}";
    b=fresh();b.finished=true;b.armed=true;char *text=g_strconcat(b.navigation,json,NULL);
    JSCValue *value=buffer(context,text);g_free(text);
    receipt(NULL,value,&b);CHECK(!b.invalid&&b.client.count==1&&reads==1);
    g_object_unref(value);
    b=fresh();b.finished=true;b.armed=false;text=g_strconcat(b.navigation,json,NULL);value=buffer(context,text);g_free(text);
    unsigned unarmed_reads=reads;receipt(NULL,value,&b);CHECK(!b.invalid&&reads==unarmed_reads&&b.client.count==0);g_object_unref(value);
    b=fresh();b.finished=true;b.armed=true;value=jsc_context_evaluate(context,"new ArrayBuffer(1024*1024)",-1);
    unsigned before=reads;receipt(NULL,value,&b);CHECK(b.invalid&&reads==before);g_object_unref(value);
    b=fresh();b.finished=true;b.armed=true;value=jsc_value_new_string(context,"forged-string");receipt(NULL,value,&b);CHECK(b.invalid&&reads==before);g_object_unref(value);
    b=fresh();b.finished=true;b.armed=true;text=g_strconcat("ffffffffffffffffffffffffffffffff",json,NULL);value=buffer(context,text);g_free(text);receipt(NULL,value,&b);CHECK(b.invalid&&b.client.count==0);g_object_unref(value);
    b=fresh();value=buffer(context,json);before=reads;receipt(NULL,value,&b);CHECK(!b.invalid&&reads==before&&b.client.count==0);g_object_unref(value);
    b=fresh();b.finished=true;b.armed=true;current_uri=ACK_PRODUCTION_URI "#hash";value=buffer(context,json);before=reads;receipt(NULL,value,&b);CHECK(reads==before&&b.client.count==0);g_object_unref(value);
    g_object_unref(context);
    prepare_early_model();
    printf("WPE/JSC callback model: %u assertions PASS; no WebView/IPC/presentation gate\n",tests);
}
