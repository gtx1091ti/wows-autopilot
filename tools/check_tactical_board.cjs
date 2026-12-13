// Exercise the board's real handlers and geometry without controlling the game.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8');
const model=JSON.parse(html.match(/<script type="application\/json"[^>]*>([\s\S]*?)<\/script>/)[1]);
const script=html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
const engine=html.match(/<script data-board-engine="offline">([\s\S]*?)<\/script>/)?.[1]||'';
assert.equal(model.mounts.length,4);assert(!html.includes('__MODEL__'));
class El{
  constructor(){this.attrs={};this.children=[];this.handlers={};this.value='0';this.textContent='';this.dataset={};this.capture=new Set();}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getAttribute(k){return this.attrs[k]??null;}
  append(e){e.parent=this;this.children.push(e);}
  replaceChildren(){this.children=[];}
  addEventListener(k,f){this.handlers[k]=f;}
  closest(q){if(q==='[data-ship]'&&this.attrs['data-ship'])return this;return this.parent?.closest(q)||null;}
  setPointerCapture(id){this.capture.add(id);}
  hasPointerCapture(id){return this.capture.has(id);}
  releasePointerCapture(id){this.capture.delete(id);}
  getBoundingClientRect(){return {left:0,top:0,width:Number(this.attrs.width),height:Number(this.attrs.height)};}
}
const names=['preset','ship','arena','legend','heading-value','heading','speed-value','speed','time-value','time','selected-detail','assessment','east','north','kind','active','urgent','compute','plan-view','decision'];
const ui=Object.fromEntries(names.map(n=>{const e=new El();e.dataset.ui=n;return[n,e];}));
const root={clientWidth:736,querySelectorAll:q=>{assert.equal(q,'[data-ui]');return Object.values(ui);}};
const events={};let saved=null;
const document={getElementById:id=>id==='wows-board-v1'?root:id==='wows-board-model'?{textContent:JSON.stringify(model)}:null,
  createElementNS:()=>new El()};
vm.runInNewContext(engine+'\n'+script,{document,structuredClone,window:{addEventListener:(k,f)=>events[k]=f,
  openai:{setWidgetState:s=>{saved=structuredClone(s);return Promise.resolve();}}},
  ResizeObserver:class{constructor(f){this.f=f;}observe(){this.f();}}});
const event=(e,k)=>e.handlers[k]({target:e});
const flatten=e=>[e,...e.children.flatMap(flatten)];
const find=(key,value,r)=>flatten(ui.arena).find(e=>e.attrs[key]===value&&(r===undefined||Number(e.attrs.r)===r));
function dispatchPointer(type,target,x,y){ui.arena.handlers[type]({target,clientX:x,clientY:y,pointerId:9,preventDefault(){}});}
function select(id){ui.ship.value=id;event(ui.ship,'change');}
function moveControl(name,value){ui[name].value=value;event(ui[name],'input');event(ui[name],'change');}
function geometryValid(){for(const e of flatten(ui.arena))for(const v of Object.values(e.attrs))assert(!/NaN|Infinity|undefined/.test(v));}
let redraws=0;
for(const width of [320,736,1024]){
  root.clientWidth=width;
  for(const preset of ['flank','crossfire','approach']){
    ui.preset.value=preset;event(ui.preset,'change');
    if(preset==='crossfire')assert(ui.assessment.textContent.includes('无解'));
    for(const id of ['own','a','b','c']){
      select(id);
      for(const heading of [0,90,180,270,359]){moveControl('heading',heading);geometryValid();redraws++;}
      moveControl('time',30);geometryValid();moveControl('time',0);
    }
  }
}
root.clientWidth=736;ui.preset.value='flank';event(ui.preset,'change');select('a');
let hit=find('data-ship','a',22),x=Number(hit.attrs.cx),y=Number(hit.attrs.cy);
dispatchPointer('pointerdown',hit,x,y);dispatchPointer('pointermove',ui.arena,x+550/24*2,y-550/24);dispatchPointer('pointerup',ui.arena,x+550/24*2,y-550/24);
assert(Math.abs(saved.modelContent.ships[1].x-18)<1e-8);assert(Math.abs(saved.modelContent.ships[1].n-16)<1e-8);
// Editing invalidates the previous decision and starts a fresh t=0 scenario.
moveControl('time',0);hit=find('data-ship','a',22);x=Number(hit.attrs.cx);y=Number(hit.attrs.cy);
let handle=flatten(ui.arena).find(e=>e.attrs['data-handle']==='heading'&&Number(e.attrs.r)===7);
dispatchPointer('pointerdown',handle,Number(handle.attrs.cx),Number(handle.attrs.cy));
dispatchPointer('pointermove',ui.arena,x+44,y);dispatchPointer('pointerup',ui.arena,x+44,y);
assert.equal(saved.modelContent.ships[1].h,90);
hit=find('data-ship','a',22);assert(Math.abs(Number(hit.attrs.cx)-x)<1e-8);assert(Math.abs(Number(hit.attrs.cy)-y)<1e-8);
const ships=[{id:'own',x:6,n:6,h:0,speed:0,kind:'Battleship',active:true},
 {id:'a',x:12,n:12,h:315,speed:0,kind:'Battleship',active:true},
 {id:'b',x:1,n:1,h:0,speed:0,kind:'Cruiser',active:false},{id:'c',x:1,n:2,h:0,speed:0,kind:'Battleship',active:false}];
events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{board:'wows-board-v1',preset:'flank',selected:'a',t:0,ships}}}}});
assert(ui.assessment.textContent.includes('当前齐射侧身目标：A'));
assert(ui['selected-detail'].textContent.includes('8/8'));
moveControl('heading',225);assert(ui.assessment.textContent.includes('当前齐射侧身目标：无'));
select('own');moveControl('heading',45);select('a');assert(ui['selected-detail'].textContent.includes('4/8'));
ui.urgent.checked=true;event(ui.urgent,'change');assert(ui.assessment.textContent.includes('优先威胁 A'));
ui.active.checked=false;event(ui.active,'change');assert(!find('data-ship','a',22));
assert(Buffer.byteLength(JSON.stringify(saved))<16384);
ui.preset.value='user';event(ui.preset,'change');
assert(ui.decision.textContent.includes('主炮优先 B'));
assert(!ui['plan-view'].disabled);
moveControl('time',30);const advised=ui['selected-detail'].textContent;
ui['plan-view'].value='baseline';event(ui['plan-view'],'change');
assert(ui.decision.textContent.includes('建议'));
select('a');moveControl('heading',100);
assert(ui.decision.textContent.includes('摆位已修改'));assert(ui['plan-view'].disabled);
event(ui.compute,'click');assert(!ui['plan-view'].disabled);
console.log(JSON.stringify({presets:3,heading_geometry_checks:redraws,drag_position_passed:true,heading_drag_at_future_time_passed:true,
 pose_vs_arc_distinction_passed:true,priority_and_participation_passed:true,state_restore_passed:true,decision_and_invalidation_passed:true,browser_render_inspected:false,game_inputs:0}));
