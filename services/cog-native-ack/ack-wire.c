/* Copyright 2026 the LumenOS authors. SPDX-License-Identifier: MIT */
#include "ack-wire.h"
#include <stdio.h>
#include <string.h>
#include <inttypes.h>
bool ack_native_flag_requested(int argc, char *const argv[]) {
    for (int i=1;i<argc;i++) {
        if (!strcmp(argv[i],"--")) break;
        if (!strcmp(argv[i],"--native-renderer-ack")) return true;
    }
    return false;
}
struct parser { const char *p, *end; };
static void ws(struct parser *p) { while (p->p < p->end && (*p->p==' ' || *p->p=='\r' || *p->p=='\n' || *p->p=='\t')) p->p++; }
static bool take(struct parser *p, char c) { ws(p); return p->p<p->end && *p->p==c ? (p->p++,true) : false; }
/* The receipt vocabulary is ASCII. Escapes, non-ASCII and embedded NUL are not
 * needed by any allowed identifier and are rejected rather than normalized. */
static bool string(struct parser *p, char *out, size_t n) {
    if (!take(p,'"')) return false;
    size_t k=0;
    while (p->p<p->end && *p->p!='"') {
        unsigned char c=(unsigned char)*p->p++;
        if (c<32 || c>=127 || c=='\\' || k+1>=n) return false;
        out[k++]=(char)c;
    }
    if (p->p==p->end) return false;
    p->p++; out[k]=0; return true;
}
static bool integer(struct parser *p, uint64_t *out) {
    ws(p); const char *start=p->p; uint64_t x=0;
    while (p->p<p->end && *p->p>='0' && *p->p<='9') {
        unsigned digit=(unsigned)(*p->p++-'0');
        if (x>(UINT64_C(9007199254740991)-digit)/10) return false;
        x=x*10+digit;
    }
    if (p->p==start || (p->p-start>1 && *start=='0')) return false;
    *out=x; return true;
}
bool ack_hex32(const char *s) {
    if (strlen(s)!=32) return false;
    for (size_t i=0;i<32;i++) if (!(s[i]>='0'&&s[i]<='9') && !(s[i]>='a'&&s[i]<='f')) return false;
    return true;
}
static bool identifier(const char *s) {
    size_t n=strlen(s); if (!n || n>64) return false;
    for (size_t i=0;i<n;i++) if (!(s[i]>='a'&&s[i]<='z') && !(s[i]>='A'&&s[i]<='Z') && !(s[i]>='0'&&s[i]<='9') && s[i]!='_' && s[i]!='-') return false;
    return true;
}
static bool surface(const char *s) { return !strcmp(s,"shown") || !strcmp(s,"cleared") || !strcmp(s,"hidden"); }
static bool card(struct parser *p) {
    if (!take(p,'{')) return false;
    unsigned seen=0;
    do {
        char key[32],value[128]; uint64_t v; unsigned bit;
        if (!string(p,key,sizeof key) || !take(p,':')) return false;
        if (!strcmp(key,"publisher")) bit=1;
        else if (!strcmp(key,"id")) bit=2;
        else if (!strcmp(key,"revision")) bit=4;
        else if (!strcmp(key,"generation")) bit=8;
        else if (!strcmp(key,"state")) bit=16;
        else return false;
        if (seen&bit) return false;
        seen|=bit;
        if (bit==4) { if (!integer(p,&v) || !v) return false; }
        else {
            if (!string(p,value,sizeof value)) return false;
            if ((bit<=2 && !identifier(value)) || (bit==8 && !ack_hex32(value)) || (bit==16 && strcmp(value,"shown"))) return false;
        }
    } while (take(p,','));
    return seen==31 && take(p,'}');
}
bool ack_body_valid(const char *s, size_t n) {
    if (!n || n>ACK_BODY_MAX) return false;
    struct parser p={s,s+n}; unsigned seen=0;
    if (!take(&p,'{')) return false;
    do {
        char key[32],value[128]; uint64_t v; unsigned bit;
        if (!string(&p,key,sizeof key) || !take(&p,':')) return false;
        if (!strcmp(key,"indicator_seq")) bit=1;
        else if (!strcmp(key,"voice_seq")) bit=2;
        else if (!strcmp(key,"indicator")) bit=4;
        else if (!strcmp(key,"voice")) bit=8;
        else if (!strcmp(key,"card")) bit=16;
        else if (!strcmp(key,"epoch")) bit=32;
        else return false;
        if (seen&bit) return false;
        seen|=bit;
        if (bit<=2) { if (!integer(&p,&v)) return false; }
        else if (bit==16) { if (!card(&p)) return false; }
        else { if (!string(&p,value,sizeof value) || (bit==32 ? !ack_hex32(value) : !surface(value))) return false; }
    } while (take(&p,','));
    if ((seen&15)!=15 || !take(&p,'}')) return false;
    ws(&p); return p.p==p.end;
}
static bool uuid(const char *s) {
    if (strlen(s)!=36) return false;
    for (int i=0;i<36;i++) {
        if (i==8||i==13||i==18||i==23) { if(s[i]!='-') return false; }
        else if (!(s[i]>='0'&&s[i]<='9') && !(s[i]>='a'&&s[i]<='f')) return false;
    }
    return true;
}
bool ack_challenge_parse(const char *s,size_t n,const char bridge[33],struct ack_challenge *out) {
    if (!n || n>ACK_FRAME_MAX || !ack_hex32(bridge)) return false;
    struct parser p={s,s+n}; struct ack_challenge c={0}; unsigned seen=0;
    if (!take(&p,'{')) return false;
    do {
        char key[32],value[80]; uint64_t v; unsigned bit;
        if (!string(&p,key,sizeof key) || !take(&p,':')) return false;
        const char *keys[]={"type","schema","boot","control_generation","launch_generation","bridge_instance","nonce"};
        unsigned i; for(i=0;i<7;i++) if (!strcmp(key,keys[i])) break;
        if(i==7) return false;
        bit=1u<<i;
        if(seen&bit) return false;
        seen|=bit;
        if(i==1) { if(!integer(&p,&v)||v!=1) return false; continue; }
        if(!string(&p,value,sizeof value)) return false;
        if(i==0) { if(strcmp(value,"renderer-challenge")) return false; }
        else if(i==2) { if(!uuid(value)) return false; strcpy(c.boot,value); }
        else { if(!ack_hex32(value)) return false;
            if(i==3) strcpy(c.control_generation,value);
            if(i==4) strcpy(c.launch_generation,value);
            if(i==5 && strcmp(value,bridge)) return false;
            if(i==6) strcpy(c.nonce,value);
        }
    } while(take(&p,','));
    if(seen!=127 || !take(&p,'}')) return false;
    ws(&p); if(p.p!=p.end) return false;
    *out=c; return true;
}
int ack_envelope(char *out,size_t cap,const struct ack_challenge *c,const char bridge[33],const char nav[33],uint64_t counter,int64_t ns,const char *body,size_t n) {
    if(!ack_hex32(bridge)||!ack_hex32(nav)||!counter||counter>UINT64_C(9007199254740991)||ns<0||!ack_body_valid(body,n)) return -1;
    int len=snprintf(out,cap,"{\"type\":\"renderer-ack\",\"schema\":1,\"boot\":\"%s\",\"control_generation\":\"%s\",\"launch_generation\":\"%s\",\"bridge_instance\":\"%s\",\"nonce\":\"%s\",\"navigation_generation\":\"%s\",\"counter\":%"PRIu64",\"created_ns\":%"PRId64",\"ack\":%.*s}",c->boot,c->control_generation,c->launch_generation,bridge,c->nonce,nav,counter,ns,(int)n,body);
    return len<0 || (size_t)len>=cap || (size_t)len>ACK_FRAME_MAX ? -1 : len;
}
