// Offline DOM harness: exercises every scene/time selection without a browser.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8');
assert(!html.includes('__REHEARSAL_DATA__'));
assert(Buffer.byteLength(html)<1_000_000);
const data=JSON.parse(html.match(/<script type="application\/json"[^>]*>([\s\S]*?)<\/script>/)[1]);
const script=html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
class Element{
  constructor(){this.attrs={};this.children=[];this.handlers={};this.value='0';this.textContent='';}
  setAttribute(k,v){this.attrs[k]=v;}
  append(e){this.children.push(e);}
  replaceChildren(){this.children=[];}
  addEventListener(k,v){this.handlers[k]=v;}
}
const select=new Element(),slider=new Element(),svg=new Element(),time=new Element(),status=new Element(),legend=new Element();
const elements={'[data-role="scenario"]':select,input:slider,svg,'[data-role="time"]':time,'[data-role="status"]':status,'[data-role="legend"]':legend};
const root={clientWidth:736,querySelector:q=>{assert(q in elements);return elements[q];}};
const events={};
const document={getElementById:id=>id==='wows-tactical-rehearsal'?root:id==='wows-rehearsal-data'?{textContent:JSON.stringify(data)}:null,
  createElement:()=>new Element(),createElementNS:()=>new Element()};
let draws=0;
vm.runInNewContext(script,{document,window:{addEventListener:(k,f)=>events[k]=f},ResizeObserver:class{constructor(f){this.f=f;}observe(){this.f();}}});
for(const width of [320,736,1024]){
  root.clientWidth=width;
  for(const c of [...data.cases,...data.switches]){
    select.value=c.id;select.handlers.change();
    for(const t of [0,c.rows.at(-1).t/2,c.rows.at(-1).t]){
      slider.value=t;slider.handlers.input();draws++;
      assert(status.textContent.length>0);assert(svg.children.length>0);
      assert.equal(Number(svg.attrs.width),width);
      for(const e of svg.children)for(const value of Object.values(e.attrs))assert(!/NaN|Infinity|undefined/.test(String(value)));
    }
  }
}
events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{scenario:'opposite-side',time_seconds:48}}}}});
assert.equal(select.value,'opposite-side');assert(status.textContent.includes('8/8'));
console.log(JSON.stringify({scene_count:data.cases.length+data.switches.length,draws,restored_state:true,dom_harness:true,actual_browser_render_verified:false}));
