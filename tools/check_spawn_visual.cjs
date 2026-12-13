const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8');
const data=JSON.parse(html.match(/<script type="application\/json"[^>]*>([\s\S]*?)<\/script>/)[1]);
const script=html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
class El{
  constructor(){this.attrs={};this.children=[];this.handlers={};this.dataset={};this.value='0';this.textContent='';}
  setAttribute(k,v){this.attrs[k]=String(v);}append(...children){this.children.push(...children);}replaceChildren(){this.children=[];}
  addEventListener(k,f){this.handlers[k]=f;}
}
const names=['scene','scale','time','timecontrol','slider','status','arena','detail'],ui=Object.fromEntries(names.map(n=>{const e=new El();e.dataset.ui=n;return[n,e];}));
const buttons=['start','contact','end'].map(n=>{const e=new El();e.dataset.moment=n;return e;});
const root={clientWidth:736,querySelectorAll:q=>q==='[data-ui]'?Object.values(ui):q==='[data-moment]'?buttons:[]};
const events={},document={getElementById:id=>id==='spawn-combat-replay'?root:id==='spawn-data'?{textContent:JSON.stringify(data)}:null,
  createElement:()=>new El(),createElementNS:()=>new El()};
vm.runInNewContext(script,{document,window:{addEventListener:(k,f)=>events[k]=f},ResizeObserver:class{constructor(f){this.f=f;}observe(){this.f();}}});
const flatten=e=>[e,...e.children.flatMap(flatten)];let checks=0;
for(const width of [320,736,1024])for(const c of data){
  root.clientWidth=width;ui.scene.value=c.id;ui.scene.handlers.change();
  assert.equal(ui.timecontrol.hidden,!!c.snapshotOnly);
  for(const b of buttons){b.handlers.click();checks++;assert(ui.status.textContent&&ui.detail.textContent);
    for(const e of flatten(ui.arena))for(const v of Object.values(e.attrs))assert(!/NaN|undefined|Infinity/.test(v));
    assert(Number(ui.arena.attrs.width)===width);}
  ui.slider.value=Math.min(110,c.rows.at(-1)[0]);ui.slider.handlers.input();checks++;assert(ui.time.textContent);
}
events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{view:'spawn-combat-replay',scene:'dd-inbound-left-32',time:78.5}}}}});
assert.equal(ui.scene.value,'dd-inbound-left-32');assert.equal(ui.time.textContent,'78.5 秒');assert(ui.detail.textContent.includes('处理时间'));
assert(Buffer.byteLength(html)<1_000_000);assert(!/<!doctype|<html|<head|<body|fetch\(/i.test(html));
console.log(JSON.stringify({cases:data.length,interactionChecks:checks,stateRestore:true,gameInputs:0,actualBrowserRenderVerified:false,bytes:Buffer.byteLength(html)}));
