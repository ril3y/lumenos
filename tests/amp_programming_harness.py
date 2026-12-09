#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
# Host-only compile of actual patched driver functions with faulting providers.
# No kernel, device, firmware or target command is executed. LeakSanitizer is
# unavailable under this runner's ptrace; ASan and UBSan remain enabled.
from pathlib import Path
import subprocess,re,sys
here=Path(sys.argv[2]).resolve()
s=Path(sys.argv[1]).read_text()
def function(name):
    match=re.search(r'^static [^\n]*\b'+name+r'\(',s,re.M)
    assert match,name
    start=match.start(); brace=s.index('{',match.end()); depth=0
    # These bodies have balanced braces even inside JSON printf literals.
    for i in range(brace,len(s)):
        if s[i]=='{':depth+=1
        elif s[i]=='}':
            depth-=1
            if not depth:return s[start:i+1]+'\n'
    raise ValueError(name)
def declaration(name):
    at=s.index(name);start=s.rfind('\n',0,at)+1;end=s.index('};',at)+2
    return s[start:end]+'\n'
pre=r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <stdarg.h>
#include <errno.h>
#include <sys/types.h>
typedef uint8_t u8; typedef uint64_t u64;
#define SHA256_DIGEST_SIZE 32
#define U64_MAX UINT64_MAX
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define container_of(p,t,f) ((t*)((char*)(p)-offsetof(t,f)))
#define NOTIFY_OK 1
#define REGULATOR_EVENT_PRE_DISABLE 1
#define REGULATOR_EVENT_DISABLE 2
#define REGULATOR_EVENT_UNDER_VOLTAGE 4
#define REGULATOR_EVENT_FAIL 8
struct work_struct {int unused;};
struct mutex {int held;};
struct device {void *owner;};
struct device_attribute {int unused;};
struct i2c_client {struct device dev;};
struct regulator; struct gpio_desc;
struct notifier_block {int (*notifier_call)(struct notifier_block*,unsigned long,void*);};
struct regmap {unsigned calls,fail_at;};
static int regmap_write(struct regmap *rm,unsigned reg,unsigned val) {
 assert(reg<=127 && val<=255);rm->calls++;return rm->calls==rm->fail_at?-EIO:0;
}
static int regmap_bulk_write(struct regmap *rm,unsigned reg,const void *v,size_t n) {
 assert(v && n && reg<=127 && n<=128-reg);rm->calls++;return rm->calls==rm->fail_at?-EIO:0;
}
static void mutex_lock(struct mutex *m){assert(!m->held);m->held=1;}
static void mutex_unlock(struct mutex *m){assert(m->held);m->held=0;}
static void usleep_range(unsigned low,unsigned high){assert(low<=high);}
static void cancel_work_sync(struct work_struct *work){(void)work;}
static void *dev_get_drvdata(struct device *dev){return dev->owner;}
static int sysfs_emit(char *out,const char *format,...) {va_list a;va_start(a,format);int n=vsnprintf(out,4096,format,a);va_end(a);return n;}
#define dev_err(...) ((void)0)
#define WRITE_ONCE(destination,value) ((destination)=(value))
'''
regs='\n'.join(line for line in s.splitlines() if line.startswith('#define REG_') or line.startswith('#define DCTRL'))
parts=[pre,regs,declaration('static const uint8_t dsp_cfg_preboot[]'),declaration('static const uint32_t tas5805m_volume[]'),declaration('struct tas5805m_priv {')]
parts += [function(name) for name in ['tas5805m_failed','set_dsp_scale','tas5805m_refresh','lumenos_dsp_status_show','send_cfg','do_work','tas5805m_supply_event','tas5805m_suspend']]
parts += [r'''
static const uint8_t payload[]={0,0,0x20,0x55};
static void init(struct tas5805m_priv *p,struct regmap *r,struct i2c_client *i) {
 memset(p,0,sizeof(*p));memset(r,0,sizeof(*r));memset(i,0,sizeof(*i));
 p->i2c=i;i->dev.owner=p;p->regmap=r;p->dsp_cfg_data=(uint8_t*)payload;p->dsp_cfg_len=sizeof(payload);p->dsp_named=true;
 strcpy(p->dsp_filename,"tas5805m_dsp_tweeters.bin");memset(p->dsp_sha256,'1',64);
}
static void state(struct tas5805m_priv *p,const char *want) {
 char out[4096],needle[64];int n=lumenos_dsp_status_show(&p->i2c->dev,NULL,out);assert(n>0 && n<4096);
 snprintf(needle,sizeof(needle),"\"state\":\"%s\"",want);assert(strstr(out,needle));assert(!p->lock.held);
}
int main(void){
 struct tas5805m_priv p;struct regmap r;struct i2c_client i;
 init(&p,&r,&i);state(&p,"pending");do_work(&p.work);state(&p,"programmed");
 unsigned total=r.calls;assert(total>15 && p.dsp_generation==1 && p.dsp_loaded);
 char success[4096];lumenos_dsp_status_show(&i.dev,NULL,success);puts(success);
 for(unsigned n=1;n<=total;n++){
  init(&p,&r,&i);r.fail_at=n;do_work(&p.work);state(&p,"failed");
  assert(r.calls==n && p.dsp_write_error==-EIO && !p.dsp_generation && !p.dsp_loaded);
  do_work(&p.work);assert(r.calls==n);state(&p,"failed");
 }
 init(&p,&r,&i);do_work(&p.work);r.calls=0;do_work(&p.work);unsigned warm=r.calls;
 assert(warm>0 && warm<total && p.dsp_generation==1);state(&p,"programmed");
 for(unsigned n=1;n<=warm;n++){
  init(&p,&r,&i);do_work(&p.work);r.calls=0;r.fail_at=n;do_work(&p.work);
  assert(r.calls==n && p.dsp_generation==1);state(&p,"failed");do_work(&p.work);assert(r.calls==n);
 }
 const uint8_t malformed[][8]={{0xfd,0},{0xfd,1},{0xfd,3,0x20,1},{0xf0,0},{0xf0,4,1,2},{0xff,1},{0x80,1},{1}};
 const unsigned lengths[]={2,2,4,2,4,2,2,1};
 for(unsigned n=0;n<ARRAY_SIZE(lengths);n++){
  uint8_t data[10]={0,0};memcpy(data+2,malformed[n],lengths[n]);r=(struct regmap){0};
  assert(send_cfg(&r,data,lengths[n]+2)==-EINVAL);assert(!r.calls);
 }
 const uint8_t controls[]={0,0,0xfe,1,0xfd,3,0x20,0xaa,0xbb,0xf0,3,'o','k'};
 r=(struct regmap){0};assert(!send_cfg(&r,controls,sizeof(controls)));assert(r.calls==2);
 for(unsigned n=1;n<=2;n++){r=(struct regmap){.fail_at=n};assert(send_cfg(&r,controls,sizeof(controls))==-EIO);assert(r.calls==n);}
 init(&p,&r,&i);do_work(&p.work);assert(!tas5805m_suspend(&i.dev));state(&p,"pending");
 do_work(&p.work);state(&p,"programmed");assert(p.dsp_generation==2);
 const unsigned events[]={REGULATOR_EVENT_PRE_DISABLE,REGULATOR_EVENT_DISABLE,REGULATOR_EVENT_UNDER_VOLTAGE,REGULATOR_EVENT_FAIL};
 for(unsigned n=0;n<ARRAY_SIZE(events);n++){
  init(&p,&r,&i);do_work(&p.work);unsigned calls=r.calls;
  tas5805m_supply_event(&p.pvdd_notifier,events[n],NULL);state(&p,"failed");assert(p.dsp_write_error==-EHOSTDOWN);
  do_work(&p.work);assert(r.calls==calls);
 }
 init(&p,&r,&i);p.dsp_generation=U64_MAX;do_work(&p.work);state(&p,"failed");assert(!r.calls && p.dsp_write_error==-EOVERFLOW);
 init(&p,&r,&i);p.dsp_named=false;do_work(&p.work);state(&p,"unqualified");
 char out[4096];lumenos_dsp_status_show(&i.dev,NULL,out);puts(out);
 printf("PASS: %u fresh + %u warm fault boundaries; malformed/metadata/suspend/supply/generation/default cases\n",total,warm);
 return 0;
}
''']
(here/'host.c').write_text('\n'.join(parts))
subprocess.run(['cc','-std=c11','-O1','-g','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(here/'host.c'),'-o',str(here/'host')],check=True)
subprocess.run([str(here/'host')],check=True,env={'ASAN_OPTIONS':'detect_leaks=0'})
