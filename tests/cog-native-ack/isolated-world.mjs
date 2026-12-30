// Isolated-script logic model only; not a WebKit world/structured-clone gate.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const template=fs.readFileSync(new URL('../../services/cog-native-ack/isolated-world.js',import.meta.url),'utf8');
const uri='http://127.0.0.1:8080/ui/lumenos-ui/?kiosk=1&input=native';
const nav='0123456789abcdef0123456789abcdef';
let count=0;
function fixture({frame=false,url=uri}={}) {
    const callbacks=[],sent=[],listeners=new Map();
    const window={}; const top=frame?{}:window;
    const context={window,top,location:{href:url},TextEncoder,Uint8Array,
        requestAnimationFrame:fn=>callbacks.push(fn),
        document:{addEventListener:(name,fn)=>listeners.set(name,fn)},
        webkit:{messageHandlers:{rendererReceipt:{postMessage:b=>sent.push(new Uint8Array(b))}}}};
    vm.createContext(context);
    let i=0;const values=[uri,nav,uri,'rendererReceipt'];
    vm.runInContext(template.replaceAll('%s',()=>values[i++]),context);
    return {context,sent,listeners,
        emit:detail=>listeners.get('lumenos-renderer-ack')?.({detail}),
        frame:()=>{const work=callbacks.splice(0);work.forEach(fn=>fn());}};
}
const good=JSON.stringify({indicator_seq:1,voice_seq:2,indicator:'shown',voice:'hidden'});
{
    const f=fixture();assert.equal(f.listeners.size,1);count++;
    f.emit(good);assert.equal(f.sent.length,0);count++;
    f.context.__lumenosReceiptReady();f.emit(good);assert.equal(f.sent.length,0);count++;
    f.frame();f.emit(good);assert.equal(f.sent.length,0);count++;
    f.frame();f.emit(good);assert.equal(f.sent.length,1);count++;
    assert.equal(new TextDecoder().decode(f.sent[0]),nav+good);count++;
    f.context.__lumenosReceiptReady();f.emit(good);assert.equal(f.sent.length,1);count++;
    f.frame();f.frame();f.emit(good);assert.equal(f.sent.length,2);count++;
    for(const bad of [null,{},[],1,'','x'.repeat(1025),'é'.repeat(600)]) f.emit(bad);
    assert.equal(f.sent.length,2);count++;
    f.context.location.href=uri+'#changed';f.emit(good);assert.equal(f.sent.length,2);count++;
    assert.equal(f.listeners.has('message'),false);count++;
}
for(const options of [{frame:true},{url:uri+'#hash'},{url:'https://example.invalid/'}]) {
    const f=fixture(options);assert.equal(f.listeners.size,0);count++;
    assert.equal(f.context.__lumenosReceiptReady,undefined);count++;
}
console.log(`isolated script: ${count} assertions PASS (logic model only)`);
