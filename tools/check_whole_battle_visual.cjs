/* Offline interaction and source-consistency checks; no browser or game input. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const path=process.argv[2]||'output/whole-battle-replay.html';
const html=fs.readFileSync(path,'utf8'),data=JSON.parse(html.match(/<script type="application\/json"[^>]*>([\s\S]*?)<\/script>/)[1]);
const script=html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
class El{
  constructor(tag='element'){this.tag=tag;this.attrs={};this.children=[];this.handlers={};this.dataset={};this.value='0';this.textContent='';}
  setAttribute(k,v){this.attrs[k]=String(v);}append(...children){this.children.push(...children);}replaceChildren(...children){this.children=[...children];}
  addEventListener(k,f){this.handlers[k]=f;}
}
const names=['scene','event','time','slider','motion','combat','arena','health','repair','ammo','guns','fire','contacts'];
const ui=Object.fromEntries(names.map(n=>{const e=new El();e.dataset.ui=n;return[n,e];})),root={clientWidth:736,querySelectorAll:()=>Object.values(ui)};
const events={},saved=[],document={getElementById:id=>id==='whole-battle-replay'?root:id==='whole-battle-data'?{textContent:JSON.stringify(data)}:null,
  createElement:tag=>new El(tag),createElementNS:(_,tag)=>new El(tag)};
const window={openai:{setWidgetState:s=>{saved.push(s);return Promise.resolve();}},addEventListener:(k,f)=>events[k]=f};
vm.runInNewContext(script,{document,window,ResizeObserver:class{constructor(f){this.f=f;}observe(){this.f();}}});
const flatten=e=>[e,...e.children.flatMap(flatten)];assert.equal(saved.length,0);
assert.equal(ui.scene.value,'original-failure-layout-32-complete');
const sourceNames=['open-32-complete','islands-36-complete','wide-48x36-transfer','torpedo-run-crossing-32','original-failure-layout'];
let interactions=0,sourceChecks=0;
for(let ci=0;ci<data.cases.length;ci++){
  const c=data.cases[ci],raw=fs.readFileSync(`output/full-battle/${sourceNames[ci]}-incoming.json`),source=JSON.parse(raw);
  assert.equal(crypto.createHash('sha256').update(raw).digest('hex'),c.sourceSha256);
  assert.equal(c.rows.length,source.rows.length);assert.equal(c.width,source.scene.map.widthKm);assert.equal(c.height,source.scene.map.heightKm);
  assert.equal(c.events.length,source.executionEvents.filter(e=>e.kind==='main_salvo').length);
  for(let i=0;i<c.rows.length;i++){
    const r=c.rows[i],s=source.rows[i];assert.equal(r.o[4],s.applied.gear);assert.equal(r.o[5],s.applied.rudder);
    assert.deepEqual(r.e.map(e=>e[0]),s.enemies.map(e=>e.id));assert.equal(r.q.length,s.torpedoes.length);
    assert.deepEqual(r.removed,s.confirmedRemovedIds);assert.equal(r.b.length,4);
    for(let k=0;k<4;k++)assert(Math.abs(r.b[k][0]-Math.max(0,s.bank[k].readyAt-s.t))<=.051);
    sourceChecks++;
  }
  for(const width of [320,736]){
    root.clientWidth=width;ui.scene.value=c.id;ui.scene.handlers.change();
    const indices=[...new Set([0,...c.nodes.map(n=>n[0]),...c.rows.map((r,i)=>r.q.length?i:-1).filter(i=>i>=0),c.rows.length-1])];
    for(const index of indices){
      const r=c.rows[index];ui.slider.value=index;ui.slider.handlers.input();interactions++;
      assert.equal(ui.time.textContent,r.t.toFixed(1)+' 秒');assert.equal(Number(ui.arena.attrs.width),width);
      assert(ui.motion.textContent.includes('已执行'));assert(ui.health.textContent.includes('HP'));assert(ui.guns.textContent.includes('炮座4'));
      assert(ui.fire.textContent.includes(String(c.events.filter(e=>e[0]<=r.t+.01).length)));
      const elements=flatten(ui.arena);for(const e of elements)for(const v of Object.values(e.attrs))assert(!/NaN|undefined|Infinity/.test(v));
      const labels=elements.filter(e=>e.tag==='text'&&/^[A-Z]\d*(?: 失联)?$/.test(e.textContent)).map(e=>e.textContent.split(' ')[0]);
      assert.deepEqual(labels.sort(),r.e.map(e=>e[0]).sort());
      if(index===c.rows.length-1)assert(ui.combat.textContent.includes('模型判定：胜利'));
    }
    ui.event.value=String(c.nodes.length-1);ui.event.handlers.change();assert.equal(Number(ui.slider.value),c.rows.length-1);interactions++;
  }
}
const c=data.cases[1],index=10,before=saved.length;
events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{view:'whole-battle-replay',scene:c.id,index}}}}});
assert.equal(ui.scene.value,c.id);assert.equal(Number(ui.slider.value),index);assert.equal(saved.length,before);
assert(Buffer.byteLength(html)<1_000_000);assert(!/<!doctype|<html|<head|<body|fetch\(/i.test(html));
const result={cases:data.cases.length,sourceRowChecks:sourceChecks,interactionChecks:interactions,actualAppliedControls:true,publicRowEnemiesOnly:true,
  mainEventsFromExecutor:true,sourceHashesVerified:true,stateRestore:true,gameInputs:0,actualBrowserRenderVerified:false,bytes:Buffer.byteLength(html)};
fs.writeFileSync('output/whole-battle-visual-checks.json',JSON.stringify(result,null,2));console.log(JSON.stringify(result));
