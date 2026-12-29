// Offline evaluation of the arithmetic subset shared by Unbound and JS.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const binding = JSON.parse(fs.readFileSync(0,'utf8'));
const compile = expr => Function('scope', 'with (scope) { return ('+expr+'); }');
const handlers = new Map(), fields = [], watches = [], writes = [];
const reveal = new Map(), pickerExtents = [];
for (const [verb,src] of binding) {
  if (verb === 'var') { fields.push(compile(src));continue; }
  const [rawName,body,action] = src.split(';');
  const name = rawName.trim().slice(1,-1);
  if (verb === 'catch') handlers.set(name,compile(body));
  if (verb === 'dispatch') reveal.set(name,compile(action));
  if (verb === 'style' && name==='height') pickerExtents.push(compile(body));
  if (verb === 'watch' && /^(pv|apHasFleet|apCanStart|apD|apNext)/.test(name)) watches.push([name,compile(body)]);
  if (verb === 'action') writes.push({event:name,op:compile(body),write:compile(action)});
}
const fleet=[1,2,4,5,6,7,10,11,12,13,14,15,16,17,18];
const groups=[[1,2,4,11,18,10,17,16],[5,6,7,15,14,13,12],[3]];
function modal(prefs={}, owned=[true,true]){
  const scope={stageWidth:1920,stageHeight:1080,apSection:prefs,apRunning:false,apOnline:true};
  fleet.forEach((slot,i)=>scope['apHas'+slot]=!!owned[i]);
  const refresh=()=>{ for (const [key,watch] of watches) scope[key]=watch(scope); };
  for(const f of fields) Object.assign(scope,f(scope));
  refresh();
  const act=(...events)=>{
    for (const event of events) {
      for(const rule of writes)if(event===rule.event&&rule.op(scope)==='setUserPref'){
        const p=rule.write(scope);prefs[p.subName]=p.value;
      }
      if(event==='apStart')continue; // Only preference writes precede the modal close dispatch.
      assert.ok(typeof event!=='string'||handlers.has(event),event);
      Object.assign(scope,typeof event==='string'?handlers.get(event)(scope):event);
      refresh();
    }
    return scope;
  };
  return {scope,act};
}
const prefs={gtxap_guard:0,gtxap_count:6,gtxap_ship:2,gtxap_plan_first:1};
// All inventory masks, including holes, locked variants and no playable ship.
// Order 3 is the legacy "any ship" identifier and appears at the end.
assert.equal(reveal.size,32);
for(let mask=0;mask<(1<<fleet.length);++mask) {
  const owned=fleet.map((_,i)=>!!(mask&(1<<i)));
  const visible=fleet.filter((_,i)=>owned[i]);
  if(visible.length) visible.push(3);
  const ui=modal({},owned);
  const state=ui.act('pvOpen1');
  const locations=new Map();
  let rows=0;
  for(const group of groups){
    const available=group.filter(slot=>visible.includes(slot));
    available.forEach((slot,i)=>locations.set(slot,rows+Math.floor(i/3)));
    rows+=Math.ceil(available.length/3);
  }
  assert.equal(state.pvPoolSize,visible.length);
  assert.equal(state.pvPoolRows,rows);
  const heights=[[480,1],[687,1],[688,2],[720,2],[767,2],[768,3],[864,3],[1080,3],[4320,3]];
  for(const [h,limit] of (mask<64||mask===(1<<fleet.length)-1 ? heights:[heights[mask%heights.length]])) {
    ui.act({stageHeight:h});
    const shown=Math.max(1,Math.min(rows,limit));
    assert.equal(state.pvRowsShown,shown);
    assert.equal(state.pvOverflow,rows>shown);
    assert.equal(state.pvSheetHeight,145+(shown-1)*68);
    // Check the values the actual scroll area sees, including its clipping
    // viewport and the separate caption / tile strips, not only model rows.
    const extents=groups.flatMap(g=>{
      const height=Math.ceil(g.filter(s=>visible.includes(s)).length/3)*68;
      return [height,height];
    });
    assert.deepEqual(pickerExtents.map(get=>get(state)),
      [state.pvSheetHeight-7,shown*68,rows*68,...extents].map(h=>h+'px'));
    assert.ok(14+shown*68<=85+state.pvPickExtra);
    assert.ok(85+state.pvPickExtra+42<=state.pvSheetHeight-7);
    assert.ok((400+state.pvSheetHeight)*state.pvScale+64<=h);
    visible.forEach((slot,i)=>{
      for(const mode of [1,2]) {
        const row=reveal.get('pvModify'+mode+slot)(state);
        assert.equal(row,locations.get(slot));
        const start=Math.min(row,Math.max(0,rows-shown));
        assert.ok(row>=start && row<start+shown);
      }
    });
  }
}
// Port 13699633, 1920 x 1083 at 125% UI scale. All except the second
// battleship were unlocked. Both sheets were blank despite a valid queue.
for(const mode of [1,2]){
  const sample=modal({gtxap_plan_first:1,gtxap_plan_c11:1001},fleet.map(s=>s!==2&&s<=15));
  const page=sample.act({stageWidth:1536,stageHeight:867},'pvOpen'+mode);
  assert.deepEqual([page.pvGroupSize1,page.pvGroupSize2,page.pvPoolRows,page.pvRowsShown],[4,7,6,3]);
  assert.equal(page.pvOverflow,true);
  assert.equal(page.pvHas3,true);
  assert.deepEqual(pickerExtents.map(get=>get(page)),[
    '274px','204px','408px','136px','136px','204px','204px','68px','68px'
  ]);
  assert.equal(reveal.get('pvModify'+mode+'10')(page),1);
  assert.equal(reveal.get('pvModify'+mode+'12')(page),4);
  assert.equal(reveal.get('pvModify'+mode+'3')(page),5);
  assert.equal(page.pvQty11,1);
}
// Inventory updates change the live pool and compact ranks. Merely
// losing/receiving an entity never writes a pref or starts a duty.
for(const mode of [1,2]){
  const prefs={gtxap_plan_first:mode,['gtxap_plan_c'+mode+'17']:1002,['gtxap_plan_c'+mode+'1']:2001};
  const prior=JSON.stringify(prefs);
  const {scope:v,act:change}=modal(prefs,fleet.map(s=>s===1||s===17));
  change('pvOpen'+mode);
  assert.equal(v.pvTotal,3);
  change({apHas17:false});
  assert.equal(v.pvTotal,1);
  assert.equal(v['pvRank'+mode+'1'],1000);
  change({apHas18:true,apHas16:true});
  assert.deepEqual([v.pvGroupSize1,v.pvTotal,v.pvPicker18,v.pvPicker16],[3,1,0,0]);
  change({apHas1:false,apHas16:false,apHas18:false});
  assert.equal(v.pvHas3,false);
  assert.equal(v.apCanStart,false);
  assert.equal(JSON.stringify(prefs),prior);
  change({apHas17:true,apHas1:true});
  assert.equal(v.pvTotal,3);
}
const changing=modal({},fleet.map(()=>true));
changing.act({stageHeight:720},'pvOpen1','pvPick3','pvIncrease','pvApply','pvOpen2','pvPick1');
assert.equal(changing.scope.pvRowsShown,2);
assert.equal(changing.scope.pvOverflow,true);
changing.act({stageHeight:864});
assert.equal(changing.scope.pvRowsShown,3);
assert.equal(changing.scope.pvOverflow,true);
changing.act(Object.fromEntries(fleet.slice(2).map(k=>['apHas'+k,false])));
assert.equal(changing.scope.pvRowsShown,2);
assert.equal(changing.scope.pvOverflow,false);
assert.deepEqual([changing.scope.pvTotal,changing.scope.pvFocus,changing.scope.pvEdit],[3,1,2]);
const {act,scope:s}=modal(prefs);
act('apPlanPage','pvOpen1','pvPick1','pvIncrease','pvIncrease','pvPick3',{pvInput:'4'},'pvApply');
assert.deepEqual([s.pvCode11,s.pvCode13,s.pvTotal],[1003,2004,7]);
act('pvOpen2','pvPick3','pvIncrease','pvApply');
assert.deepEqual([s.pvQty23,s.pvTotal,s.pvRow1],[2,9,1]);
act('pvLift2','pvEnd2','pvMove2To1');
assert.deepEqual([s.pvRow1,s.pvTotal,s.pvDrag],[2,9,0]);
act('pvLift13','pvMove13ToSeat1','pvEnd13');
assert.deepEqual([s.pvLive11,s.pvLive13,s.pvLive23],[2003,1004,1002]);
act('pvLift2','pvEnd2','pvLift11','pvEnd11');
assert.deepEqual([s.pvRow1,s.pvTotal,s.pvDrag],[2,9,0]);
assert(!handlers.has('pvMove11To23'));
act('pvModify11',{pvInput:'888'},'pvModify13','pvClear','pvBack');
assert.deepEqual([s.pvLive11,s.pvLive13,s.pvTotal],[2003,1004,9]);
act('pvModify13','pvClear','pvApply');
assert.deepEqual([s.pvLive11,s.pvLive13,s.pvTotal],[1003,0,5]);
act('pvOpen2','pvPick1',{pvInput:'0'},'pvDecrease');
assert.equal(s.pvCount,1);
act({pvInput:'999'},'pvIncrease');
assert.equal(s.pvCount,999);
act('pvBack','apOptionsPage','apTglLogin','apPlanPage','apSave');
assert.equal(s.apDLogin,true);
assert.equal(s.apDGuard,false);
assert.equal(s.apCanStart,true);
assert.equal(prefs.gtxap_login,1);
assert.equal(prefs.gtxap_count,2);
assert.equal(prefs.gtxap_ship,0); // Co-op any ship is first
assert.equal(s.pvTotal,5);
assert.equal(prefs.gtxap_plan_login,1);
assert(!Object.hasOwn(prefs,'gtxap_run'));
let reload=modal(prefs);
assert.deepEqual([reload.scope.pvTotal,reload.scope.pvRow1,reload.scope.apDLogin],[5,2,true]);
assert.equal(reload.scope.apPlan,true);
reload.act('pvRemoveMode1');
assert.deepEqual([reload.scope.pvSum1,reload.scope.pvSum2,reload.scope.pvRow1],[0,2,2]);
reload.act('pvRestoreMode1');
assert.deepEqual([reload.scope.pvSum1,reload.scope.pvSum2,reload.scope.pvRow1],[3,2,2]);
reload.act('pvModify11','pvIncrease','pvRemoveMode2','pvBack');
assert.equal(reload.scope.pvTotal,3);
assert.equal(reload.scope.pvSum2,0);
assert(reload.scope.apCanStart);
reload.act('apSave');
assert.deepEqual([prefs.gtxap_ship,prefs.gtxap_count,prefs.gtxap_login],[1,3,1]);
assert(!Object.hasOwn(prefs,'gtxap_run'));
reload.act('pvRemoveMode1','apSave');
assert.equal(modal(prefs).scope.pvTotal,0);
assert.equal(prefs.gtxap_login,0);
for (const ship of [0,1,2,3,4,5,6,9,10,11,12,13,14,15,16,17]){
  const before={gtxap_ship:ship,gtxap_count:7,gtxap_guard:1,gtxap_exit:1};
  const mig=modal(before,fleet.map(()=>true));
  assert.deepEqual([mig.scope.apPlan,mig.scope.apCanStart,mig.scope.apDCount,mig.scope.apDShip],[true,true,7,ship]);
  mig.act('apOptionsPage','apTglExit','apSave');
  assert.deepEqual([before.gtxap_count,before.gtxap_ship,before.gtxap_exit],[7,ship,0]);
}
assert.equal(modal({gtxap_count:0}).scope.apDCount,1);
assert.equal(modal().scope.apCanStart,false);
// A change to the box type remains a draft until an explicit Save/Start.
for (const n of [1,2,3,4]) {
  const config={gtxap_count:1,gtxap_ship:1};
  const u=modal(config,[true,true,true,true,true,true]);
  assert.equal(u.scope.apDCollect,false);
  assert.equal(u.scope.apDBox,3);
  u.act('apOptionsPage','apBox1');
  assert.equal(u.scope.apDBox,3);
  u.act('apTglCollect','apBox'+n);
  assert.equal(u.scope.apDCollect,true);
  u.act('apPlanPage','apBox'+(n%4+1));
  assert.equal(u.scope.apDBox,n);
  u.act('apOptionsPage');
  assert.equal(config.gtxap_plan_box,undefined);
  u.act('apSave');
  assert.equal(config.gtxap_plan_box,n);
  assert.equal(config.gtxap_plan_collect,1);
  const reopened=modal(config,[true,true,true,true,true,true]);
  assert.equal(reopened.scope.apDCollect,true);
  assert.equal(reopened.scope.apDBox,n);
  reopened.act('apOptionsPage','apTglCollect','apStart');
  assert.equal(config.gtxap_plan_box,n);
  assert.equal(config.gtxap_plan_collect,0);
}
const three={gtxap_plan_c11:1008,gtxap_plan_c12:2005,gtxap_plan_c13:3002};
let gap=modal(three,[false,true]).scope;
assert.deepEqual([gap.pvLive11,gap.pvLive12,gap.pvLive13,gap.pvTotal],[0,1005,2002,7]);
assert.equal(modal(three,[false,false]).scope.pvTotal,0);
for (const a of [1,2,3]) for (const b of [1,2,3]){
 if(a===b) continue;
 let instance=modal({...three});
 let row=instance.act('pvLift1'+a,'pvMove1'+a+'ToSeat'+b,'pvEnd1'+a);
 assert.equal(row['pvRank1'+a],1000*b);
 assert.deepEqual([row.pvRank11,row.pvRank12,row.pvRank13].sort(),[1000,2000,3000]);
 assert.deepEqual([row.pvQty11,row.pvQty12,row.pvQty13,row.pvTotal],[8,5,2,15]);
}

for (const [width,height] of [[640,480],[854,480],[1024,768],[1280,720],[1440,900],[1600,900],[1920,1080],[3840,2160],[7680,4320]]){
  const d=modal({...three}),b=d.act({stageWidth:width,stageHeight:height});
  assert(b.pvScale>0 && b.pvScale<=1 && 924*b.pvScale<=width && 648*b.pvScale<=height);
  if (width>=1024 && height>=688) assert.equal(b.pvScale,1);
  d.act('pvModify12','pvEarlier','pvEarlier');
  assert.deepEqual([b.pvIndex,b.pvLive12,b.pvLive11,b.pvLive13],[1000,1005,2008,3002]);
  d.act('pvLater','pvLater','pvLater','pvApply');
  assert.deepEqual([b.pvLive11,b.pvLive12,b.pvLive13,b.pvTotal],[1008,3005,2002,15]);
  d.act('pvOpen2','pvPick3','pvApply','pvModify13','pvEarlier','pvBack');
  assert.deepEqual([b.pvLive11,b.pvLive12,b.pvLive13,b.pvLive23],[1008,3005,2002,1001]);
}
