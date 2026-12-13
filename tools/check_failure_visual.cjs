/* Offline fragment interaction/causality checks. Does not open a browser. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const path=process.argv[2]||'output/failure-engagement-review.html';
const fragment=fs.readFileSync(path,'utf8');
const data=JSON.parse(fragment.match(/<script type="application\/json"[^>]*>([\s\S]*?)<\/script>/)[1]);
const script=fragment.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
class El{
  constructor(tag='element'){this.tag=tag;this.attrs={};this.children=[];this.handlers={};this.dataset={};this.value='0';this.textContent='';}
  setAttribute(k,v){this.attrs[k]=String(v);}append(...children){this.children.push(...children);}replaceChildren(...children){this.children=[...children];}
  addEventListener(k,f){this.handlers[k]=f;}
}
const names=['branch','clock','time','milestones','arena','legend','posture','contact','note'];
const ui=Object.fromEntries(names.map(n=>{const e=new El();e.dataset.ui=n;return[n,e];}));
const root={clientWidth:736,querySelectorAll:q=>q==='[data-ui]'?Object.values(ui):[]};
const events={},saved=[];
const document={getElementById:id=>id==='failure-engagement-review'?root:id==='failure-data'?{textContent:JSON.stringify(data)}:null,
  createElement:tag=>new El(tag),createElementNS:(_,tag)=>new El(tag)};
const window={openai:{setWidgetState:s=>{saved.push(s);return Promise.resolve();}},addEventListener:(k,f)=>events[k]=f};
vm.runInNewContext(script,{document,window,ResizeObserver:class{constructor(f){this.f=f;}observe(){this.f();}}});
const flatten=e=>[e,...e.children.flatMap(flatten)];let checks=0;
const beforeSaved=saved.length;assert.equal(beforeSaved,0,'initial render must not overwrite saved state');
for(const width of [320,736,1024])for(const b of data.branches){
  root.clientWidth=width;ui.branch.value=b.id;ui.branch.handlers.change();
  for(const t of [...new Set([0,...data.nodes.map(n=>n.t),b.rows.at(-1).t])]){
    ui.time.value=t;ui.time.handlers.input();checks++;
    assert(ui.posture.textContent.includes(b.label));assert(ui.contact.textContent);
    assert.equal(Number(ui.arena.attrs.width),width);
    const elements=flatten(ui.arena);
    for(const e of elements)for(const value of Object.values(e.attrs))assert(!/NaN|undefined|Infinity/.test(value));
    const row=b.rows.filter(r=>r.t<=t+1e-6).at(-1)||b.rows[0];
    const drawnEnemyLabels=elements.filter(e=>e.tag==='text'&&/^[A-Z](?: 失联)?$/.test(e.textContent)).map(e=>e.textContent.split(' ')[0]);
    assert.deepEqual([...drawnEnemyLabels].sort(),row.enemies.map(e=>e.id).sort(),'only selected branch current known enemies may be drawn');
  }
}
for(const button of ui.milestones.children){button.handlers.click();checks++;assert(ui.clock.textContent);}
const b=data.branches.at(-1),time=b.rows[Math.floor(b.rows.length/2)].t;
const count=saved.length;
events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{view:'failure-engagement-review',branch:b.id,time}}}}});
assert.equal(ui.branch.value,b.id);assert.equal(Number(ui.clock.textContent),time);assert.equal(saved.length,count,'restore must not write state');
assert(Buffer.byteLength(fragment)<1_000_000);assert(!/<!doctype|<html|<head|<body|fetch\(/i.test(fragment));
assert(data.branches.every(b=>b.rows.every((r,i)=>i===0||r.t>b.rows[i-1].t)));
const result={branches:data.branches.length,interactionChecks:checks,causalEnemyDisplay:true,stateRestore:true,gameInputs:0,actualBrowserRenderVerified:false,bytes:Buffer.byteLength(fragment)};
fs.writeFileSync('output/failure-visual-checks.json',JSON.stringify(result,null,2));console.log(JSON.stringify(result));
