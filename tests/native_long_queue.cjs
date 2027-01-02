// Test generated Unbound expressions with a mock fleet. No game or mouse.
'use strict';
const assert=require('node:assert/strict'), fs=require('node:fs');
const {bindings,seats:places,heads,count:N}=JSON.parse(fs.readFileSync(0,'utf8'));
const run=s=>Function('v','with (v) {return ('+s+');}');
const commands={},reads=[],write=[];
let init;
for (const [name,src] of bindings){
  if (name==='var'){init=run(src);continue}
  const [ev,body,val]=src.split(';'),key=ev.trim().slice(1,-1);
  if(name==='watch' && /^(pv|apD|apCanStart|apNext|apPlan|apSet|rsRun|rsGo)/.test(key))reads.push([key,run(body)]);
  if(name==='catch')commands[key]=run(body);
  if(name==='action'&&key==='apSave')write.push([run(body),run(val)]);
}
const accept=run(places.action.split(';')[1]),acceptRow=run(heads.action.split(';')[1]);
const seatReceivers=places.zones.map(run),rowReceivers=heads.zones.map(run);
const prefs={};
const selected=Array.from({length:N},(_,i)=>i+1);
function create(w=1280,h=720){
  const v={apSection:prefs,apHasFleet:true,stageWidth:w,stageHeight:h,apRunning:false,apData:null};
  for(const i of selected) v['apCrew'+i]=v['apMine'+i]=v['apHas'+i]=true;
  Object.assign(v,init(v),{apPage:2});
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
  const visible=()=>seatReceivers.map(fn=>fn(v));
  const seats=m=>visible().filter(r=>r._lane===m).map(r=>r._key);
  const drop=(src,lane,seat)=>{
    send('pvLift'+src);
    const target=visible().find(r=>r._lane===lane&&r._seat===seat);
    assert(target);
    const owner=+String(src)[0];
    assert.equal(target._receiving,lane===owner);
    send('pvEnd'+src);
    assert.equal(accept({...target,dropResult:'accept',dropResultData:{origin:src,lane:owner}}),'');
    assert.equal(accept({...target,_origin:0,dropResult:'accept',dropResultData:null}),'');
    assert.equal(accept({...target,dropResult:'reject',dropResultData:null}),'');
    const ev=accept({...target,dropResult:'accept',dropResultData:null});
    if(ev)send(ev);
    return ev;
  };
  const dropRow=(src,position,seat=0)=>{
    send('pvLift'+src);
    const target=seat ? visible()[(position-1)*3+seat-1] : rowReceivers[position-1](v);
    const acceptHere=seat ? accept : acceptRow;
    const dispatch=(status)=>acceptHere({...target,dropResult:status,dropResultData:null});
    assert.equal(dispatch('fadeIn'),'');
    assert.equal(dispatch('reject'),'');
    const ev=dispatch('accept');
    assert.equal(!!target._receiving,!!ev);
    send('pvEnd'+src);
    if(ev)send(ev);
    return ev;
  };
  return {v,send,rows,seats,drop,dropRow};
}
const {v,send,rows,seats,drop,dropRow}=create();
const expected=m=>selected.map(s=>[s,s===N?999:s*2+m]);
for(const m of [1,2]){
  send('pvOpen'+m);
  for(const s of selected)send('pvPick'+s,{pvInput:s===N?999:s*2+m});
  send('pvOpen'+m);
  assert.deepEqual(rows(m),expected(m));
  assert.deepEqual(seats(m),selected.slice(-3).map(s=>+(String(m)+s)));
  assert.equal(v.apCanStart,false);
}
const identity=rows(1);
assert.deepEqual(seats(1),[]);
assert.equal(dropRow(1,1),'');
assert.equal(dropRow(1,1,1),'');
assert.equal(dropRow(2,2,1),'');
assert.equal(v.pvExpanded,true);
assert.equal(drop(119,2,1),'');
assert.deepEqual(rows(2),expected(2));
assert.deepEqual(rows(1),identity);
assert.equal(drop(219,2,2),'pvMove219ToSeat2');
const changed=rows(2);
assert.deepEqual(changed.slice(-3),[[17,36],[19,999],[18,38]]);
assert.deepEqual(rows(1),identity);
send('pvApply');
assert.deepEqual([v.pvLane1,v.pvLane2],[1,2]);
assert.equal(dropRow(1,1),'');
assert.equal(dropRow(1,2,2),'pvMove1To2');
assert.deepEqual([v.pvLane1,v.pvLane2],[2,1]);
assert.equal(dropRow(1,1),'pvMove1To2');
assert.deepEqual([v.pvLane1,v.pvLane2],[1,2]);
assert.equal(dropRow(1,2),'pvMove1To2');
assert.deepEqual(rows(1),identity);
assert.deepEqual(rows(2),changed);
assert.equal(drop(119,2,2),'');
assert.equal(drop(119,1,1),'pvMove119ToSeat1');
assert.deepEqual(rows(1).slice(-3),[[19,999],[17,35],[18,37]]);
assert.deepEqual(rows(2),changed);
assert.equal(drop(119,1,3),'pvMove119ToSeat3');
assert.deepEqual(rows(1),identity);
send('pvModify219','pvEarlier','pvEarlier');
assert.deepEqual(seats(2),[219,216,217]);
send('pvLater','pvLater');assert.deepEqual(rows(2),changed);
send('pvRemoveMode1','pvModify219','pvDecrease','pvRestoreMode1');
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
  assert.equal(next.v.pvViewHeight,h===480 ? 68 : 204);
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
