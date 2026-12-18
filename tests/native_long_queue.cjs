// Test generated Unbound expressions with a mock fleet. No game or mouse.
'use strict';
const assert=require('node:assert/strict'), fs=require('node:fs');
const {bindings,action,places,count:N}=JSON.parse(fs.readFileSync(0,'utf8'));
const run=s=>Function('v','with (v) {return ('+s+');}');
const commands={},reads=[],write=[];
let init;
for (const [name,src] of bindings){
  if (name==='var'){init=run(src);continue}
  const [ev,body,val]=src.split(';'),key=ev.trim().slice(1,-1);
  if(name==='watch' && /^(pv|apD|apCanStart|apNext)/.test(key))reads.push([key,run(body)]);
  if(name==='catch')commands[key]=run(body);
  if(name==='action'&&key==='apSave')write.push([run(body),run(val)]);
}
const accept=run(action.split(';')[1]);
const prefs={};
const selected=Array.from({length:N},(_,i)=>i+1);
function create(w=1280,h=720){
  const v={apSection:prefs,apHasFleet:true,stageWidth:w,stageHeight:h,apRunning:false};
  for(const i of selected) v['apHas'+i]=true;
  Object.assign(v,init(v));
  const tick=()=>{ for (const [k,get] of reads)v[k]=get(v); };
  tick();
  const send=(...events)=>{
    for(const e of events){
      if(e==='apSave')for(const [op,val]of write)if(op(v)==='setUserPref'){
         const p=val(v);prefs[p.subName]=p.value;
      }
      assert.ok(typeof e!=='string'||commands[e],String(e));
      Object.assign(v,typeof e==='string'?commands[e](v):e);
      tick();
    }
  };
  const rows=m=>selected.filter(x=>v['pvRank'+m+x]).sort((a,b)=>v['pvRank'+m+a]-v['pvRank'+m+b]).map(x=>[x,v['pvQty'+m+x]]);
  const seats=m=>Object.entries(places[m]).map(([i,expr])=>run(expr)(v));
  const drop=(src,lane,seat)=>{
    send('pvLift'+src,'pvEnd'+src);
    const target=seats(lane)[seat-1];
    const ev=accept({_key:target,_seat:seat,_lane:lane,dropResult:'accept',dropResultData:{origin:src,lane:+String(src)[0]}});
    if(ev)send(ev);
    return ev;
  };
  return {v,send,rows,seats,drop};
}
const {v,send,rows,seats,drop}=create();
const expected=m=>selected.map(s=>[s,s===N?999:s*2+m]);
for(const m of [1,2]){
  send('pvOpen'+m);
  for(const s of selected)send('pvPick'+s,{pvInput:s===N?999:s*2+m});
  send('pvApply');
  assert.deepEqual(rows(m),expected(m));
  assert.deepEqual(seats(m),selected.slice(-3).map(s=>+(String(m)+s)));
  assert.equal(v.apCanStart,false);
}
const identity=rows(1);
assert.equal(drop(119,2,1),'');
assert.deepEqual(rows(2),expected(2));
assert.deepEqual(rows(1),identity);
assert.equal(drop(219,2,2),'pvMove219ToSeat2');
const changed=rows(2);
assert.deepEqual(changed.slice(-3),[[17,36],[19,999],[18,38]]);
assert.deepEqual(rows(1),identity);
send('pvMove1To2','pvModify219','pvEarlier','pvEarlier');
assert.deepEqual(seats(2),[219,216,217]);
send('pvBack');assert.deepEqual(rows(2),changed);
send('pvRemoveMode1','pvModify219','pvDecrease','pvApply','pvRestoreMode1');
assert.deepEqual(rows(1),identity);
assert.equal(v.pvQty219,998);
assert.equal(v.pvRow1,2);
send('apSave');
assert.equal(prefs.gtxap_login,0);
assert(!Object.hasOwn(prefs,'gtxap_run'));
for(const [w,h] of [[640,480],[1280,960],[1600,900],[1920,1080],[7680,4320]]){
  const next=create(w,h);
  assert.equal(next.v.pvPoolRows,7);
  assert.equal(next.v.pvRowsShown,h===480 ? 1 : 3);
  assert(next.v.pvOverflow);
  assert.deepEqual(next.rows(1),identity);
  assert.deepEqual(next.rows(2),rows(2));
  for(let i=1;i<=N-2;i++){
    assert.deepEqual(next.seats(1),[i,i+1,i+2].map(s=>+('1'+s)));
    next.send('pvRight1');
  }
  assert.equal(next.v.pvOffset1,N-3);
  for(let i=0;i<N;i++)next.send('pvLeft1');
  assert.equal(next.v.pvOffset1,0);
}
