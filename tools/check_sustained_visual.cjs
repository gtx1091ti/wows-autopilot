const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8');
const data=JSON.parse(html.match(/<script type="application\/json"[^>]*>([\s\S]*?)<\/script>/)[1]);
const script=html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
class El{
  constructor(){this.attrs={};this.children=[];this.handlers={};this.dataset={};this.value='0';this.textContent='';}
  setAttribute(k,v){this.attrs[k]=String(v);}
  append(...children){this.children.push(...children);}
  replaceChildren(){this.children=[];}
  addEventListener(k,f){this.handlers[k]=f;}
}
const names=['scene','policy','time','slider','arena','status','event','explanation'];
const ui=Object.fromEntries(names.map(n=>{const e=new El();e.dataset.ui=n;return[n,e];}));ui.policy.value='adaptive';
const buttons=[0,1,2].map(n=>{const e=new El();e.dataset.moment=String(n);return e;});
const root={clientWidth:736,querySelectorAll:q=>q==='[data-ui]'?Object.values(ui):q==='[data-moment]'?buttons:[]};
const events={},document={getElementById:id=>id==='sustained-engagements'?root:id==='sustained-data'?{textContent:JSON.stringify(data)}:null,
  createElement:()=>new El(),createElementNS:()=>new El(),createTextNode:text=>({textContent:text,attrs:{},children:[]})};
vm.runInNewContext(script,{document,window:{addEventListener:(k,f)=>events[k]=f},ResizeObserver:class{constructor(f){this.f=f;}observe(){this.f();}}});
const flatten=e=>[e,...e.children.flatMap(flatten)];let count=0;
for(const width of [320,736,1024])for(const c of data)for(const policy of ['adaptive','fixed','greedy']){
  root.clientWidth=width;ui.scene.value=c.id;ui.policy.value=policy;ui.scene.handlers.change();
  for(const b of buttons){b.handlers.click();count++;assert(ui.status.textContent);assert(ui.explanation.children.length>=3);
    for(const e of flatten(ui.arena))for(const v of Object.values(e.attrs))assert(!/NaN|undefined|Infinity/.test(v));}
}
events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{view:'sustained-engagements',scene:'target-lost',policy:'adaptive',time:60}}}}});
assert.equal(ui.scene.value,'target-lost');assert.equal(ui.time.textContent,'60 秒');
assert(flatten(ui.arena).some(e=>e.textContent==='B?'));
events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{view:'sustained-engagements',scene:'reentry',policy:'adaptive',time:300}}}}});
assert.equal(Number(ui.slider.max),300);assert.equal(ui.time.textContent,'300 秒');
assert(Buffer.byteLength(html)<1_000_000);
console.log(JSON.stringify({cases:data.length,policy_count:3,scene_time_view_checks:count,state_restore:true,hidden_contact_label:true,actual_browser_render_verified:false,game_inputs:0}));
