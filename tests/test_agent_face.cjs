// Offline DOM contract. No browser, network, image loading, or device connection.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const path=require('node:path');

class Element {
  constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.textContent='';this.hidden=false;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=[...nodes];}
  addEventListener(name,fn){this.listeners[name]=fn;}
  set innerHTML(v){throw Error('active markup is forbidden');}
  set src(v){throw Error('remote resources are forbidden');}
}
const document={createElement:tag=>new Element(tag)};
const load=()=>import(pathToFileURL(path.join(__dirname,'../services/lumenos-control/face/assistant-cards.mjs')));

test('agent strings become literal text, never HTML, URLs or commands',async()=>{
 const {renderCards}=await load(),root=new Element('section');
 const evil='<img src="http://attacker/" onerror="run()">';
 renderCards(document,root,{schema:1,cards:[{id:'one',client_id:'hermes',title:evil,body:evil,items:[evil],expires_in:10}]},()=>{});
 const flat=e=>[e,...e.children.flatMap(flat)];const nodes=flat(root);
 assert.equal(nodes.filter(n=>n.textContent===evil).length,3);
 assert.ok(nodes.every(n=>!['img','iframe','script','a','video','audio'].includes(n.tag)));
 assert.ok(nodes.some(n=>n.textContent==='From hermes'));
});
test('dismiss is an explicit local action bound to that card, not agent markup',async()=>{
 const {renderCards}=await load(),root=new Element('section'),dismissed=[];
 renderCards(document,root,{schema:1,cards:[{id:'one',client_id:'hermes',title:'Email',body:'Hello',items:[],expires_in:10}]},id=>dismissed.push(id));
 const article=root.children[0],button=article.children.at(-1);
 assert.equal(button.tag,'button');assert.equal(button.textContent,'Dismiss');
 assert.deepEqual(dismissed,[]);button.listeners.click();assert.deepEqual(dismissed,['one']);
});
test('empty/invalid/expired feed clears the assistant region',async()=>{
 const {renderCards}=await load(),root=new Element('section');
 for(const feed of [{schema:1,cards:[]},{schema:2,cards:[]},{schema:1,cards:[{expires_in:0}]}]){
  root.append(new Element('old'));renderCards(document,root,feed,()=>{});
  assert.equal(root.children.length,0);assert.equal(root.hidden,true);
 }
});
