// Offline evaluation of the arithmetic subset shared by Unbound and JS.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const binding = JSON.parse(fs.readFileSync(0,'utf8'));
const compile = expr => Function('scope', 'with (scope) { return ('+expr+'); }');
const handlers = new Map(), fields = [], watches = [], writes = [];
const reveal = new Map(), canReveal = new Map(), pickerExtents = [];
for (const [verb,src] of binding) {
  if (verb === 'var') { fields.push(compile(src));continue; }
  const [rawName,body,action] = src.split(';');
  const name = rawName.trim().slice(1,-1);
  if (verb === 'catch') handlers.set(name,compile(body));
  if (verb === 'dispatch') {reveal.set(name,compile(action));canReveal.set(name,compile(body));}
  if (verb === 'style' && name==='height') pickerExtents.push(compile(body));
  if (verb === 'watch' && /^(pv|apHasFleet|apCanStart|apD|apNext|apPlan|apSet|rsRun|rsGo)/.test(name)) watches.push([name,body]);
  if (verb === 'action') writes.push({event:name,op:compile(body),write:compile(action)});
}
const legacy=[1,2,4,5,6,7,9,10,11,12,13,14,15,16,17,18,19,20];
const gunboats=[21,22,23,24],fleet=legacy.concat(gunboats,25,26);
const coopOnly=[9,19,20];
const groups=[[1,2,4,11,18,10,17,16,25],[5,6,7,15,14,13,12,26],gunboats,coopOnly,[3]];
// All watches in their order, as one function over plain locals. Sweeps run it a million times.
let settle=scope=>{
  const names=[...new Set([...Object.keys(scope),...watches.map(w=>w[0])])];
  settle=Function('scope','let {'+names.join(',')+'}=scope;'+watches.map(([k,body])=>k+'=('+body+');').join('\n')
    +watches.map(([k])=>'scope.'+k+'='+k+';').join(''));
  settle(scope);
};
function modal(prefs={}, owned=[true,true]){
  const scope={stageWidth:1920,stageHeight:1080,apSection:prefs,apRunning:false,apOnline:true,apData:null,apFacts:null};
  fleet.forEach((slot,i)=>scope['apCrew'+slot]=scope['apMine'+slot]=scope['apHas'+slot]=!!owned[i]);
  const refresh=()=>{ settle(scope); };
  for(const f of fields) Object.assign(scope,f(scope));
  refresh();
  assert.equal(scope.apPage,1);
  scope.apPage=2; refresh(); // the picker lives on the page of the free tasks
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

// All 24 supported hulls are in the development catalogue; role tags
// describe the task, not the equipment available on a particular ship.
{
 const all=fleet.map(()=>true);
 const v=modal({},all);
 const ids=()=>fleet.filter(k=>v.scope['pvShow'+k]);
 const selection=(...events)=>{v.act(...events);return ids()};
 const roles=new Map(groups.slice(0,4).flatMap((a,i)=>a.map(k=>[k,i])));
 const tier=new Map([[16,7],[12,7],[10,8],[17,8],[13,8],[11,9],[14,9],[18,9],[25,6],[26,6]]);
 for(const m of [1,2]){
   const pool=fleet.filter(s=>m===2||!coopOnly.includes(s));
   v.act('pvOpen'+m,'pvFilterReset');
   assert.equal(v.scope.pvShow3,true);
   assert.deepEqual(selection('pvToggleStyle1','pvToggleWeapon3'),m===1?[]:coopOnly);
   assert.equal(v.scope.pvShow3,false);
   assert.equal(v.scope.pvNStyle,1);
   assert.equal(v.scope.pvNWeapon,1);
   assert.deepEqual(selection('pvToggleClass2','pvToggleTier9'),m===1?[]:coopOnly);
   assert.equal(v.scope.pvHas1,true);
   assert.equal(v.scope.pvHas3,true);
   assert.equal(v.scope.pvTotal,0);
   assert.equal(canReveal.get('pvModify'+m+'1')(v.scope),'');
   v.act('pvPick1','pvPick3');
   assert.equal(v.scope.pvTotal,0,'hidden controls must not add a wildcard or a ship');
   assert.deepEqual(selection('pvToggleWeapon3','pvToggleWeapon2'),gunboats);
   const picked=selection('pvClearStyle','pvClearClass','pvClearTier','pvToggleWeapon3','pvToggleWeapon0');
   assert.deepEqual(picked,pool);
   assert.deepEqual(selection('pvToggleStyle0'),[]);
   assert.equal(v.scope.pvPoolSize,0);
   assert.equal(v.scope.pvOverflow,false);
   assert.ok(v.scope.pvViewHeight>0);
   v.act('pvFilterReset');
   for(let j=0;j<11;j++){
     assert.deepEqual(selection('pvToggleTier'+j),pool.filter(k=>(tier.get(k)||10)===j+1));
     v.act('pvFilterReset');
   }
   for(let j=0;j<4;j++){
     assert.deepEqual(selection('pvToggleClass'+j),pool.filter(k=>Math.min(2,roles.get(k))===j));
     v.act('pvFilterReset');
   }
   for(let j=0;j<4;j++){
     assert.deepEqual(selection('pvToggleWeapon'+j),pool.filter(k=>(roles.get(k)>=2?roles.get(k):0)===j));
     v.act('pvFilterReset');
   }
   assert.deepEqual(selection('pvToggleTier6','pvToggleTier7','pvToggleClass0','pvToggleClass1'),
     pool.filter(k=>[7,8].includes(tier.get(k))));
   assert.equal(v.scope.pvMatches,5);
   assert.deepEqual(selection('pvFilterReset'),pool);
 }
 const settings={};
 const {scope,act}=modal(settings,all);
 act('pvOpen1','pvPick4',{pvInput:1},'pvToggleClass0','pvOpen2');
 assert.equal(scope.pvFiltered,false);
 act('pvPick7',{pvInput:2},'pvPick1',{pvInput:4},'pvToggleStyle1','pvToggleWeapon3');
 assert.deepEqual([scope.pvMatches,scope.pvQty27,scope.pvQty21,scope.pvTotal],[3,2,4,7]);
 assert.equal(scope.pvFocused,true);
 act('pvIncrease','pvFilterToggle','apPage4','apPage2');
 assert.equal(scope.pvQty21,5);
 assert.equal(scope.pvFilterOpen,true);
 act('pvOpen1');
 assert.equal(scope.pvShow1,true);
 assert.equal(scope.pvShow7,false);
 assert.equal(scope.pvNClass,1);
 assert.equal(scope.pvNStyle,0);
 act('pvOpen2','pvFilterToggle');
 assert.equal(scope.pvMatches,3);
 assert.equal(scope.pvInput,5);
 assert.equal(scope.pvFocus,1);
 assert.deepEqual(settings,{});
 act('apSave');
 assert.deepEqual([settings.gtxap_plan_c14,settings.gtxap_plan_c27,settings.gtxap_plan_c21],[1001,1002,2005]);
 assert(!Object.keys(settings).some(k=>/mask|filter|gtxap_run/i.test(k)));
 const reopened=modal(settings,all);
 assert.equal(reopened.scope.pvTotal,8);
 assert.equal(reopened.scope.pvFiltered,false);
 // Selling a hull in one mode must not remove a filtered, still eligible hull.
 reopened.act('pvOpen2','pvToggleWeapon3',{apHas9:false});
 assert.deepEqual([reopened.scope.pvMatches,reopened.scope.pvTotal],[2,8]);
}
// Migrate all earlier three-tab layouts to the relative order of the
// playable modes. A third, disabled selector is never a queue source.
{
 const all=fleet.map(()=>true);
 const rows=s=>[s.pvLane1,s.pvLane2,s.pvShownTotal,s.pvStacked];
 assert(!handlers.has('pvLift3'));
 assert(!handlers.has('pvMove3To1'));
 for(const code of [123,132,213,231,312,321]){
   const first=String(code).replace('3','')[0]*1;
   const other=3-first;
   for(const source of [1,2]){
     const prefs={gtxap_plan_first:first,gtxap_plan_order:code};
     const e=modal(prefs,all),v=e.scope;
     assert.deepEqual(rows(v),[0,0,0,false]);
     e.act('pvMove1To2');
     assert.equal(v.pvFirst,first);
     e.act('pvOpen2','pvPick9',{pvInput:5},'pvApply');
     assert.deepEqual(rows(v),[2,0,5,false]);
     e.act('pvOpen1');
     assert.deepEqual(rows(v),[1,0,0,false]);
     e.act('pvPick1',{pvInput:4},'pvMove2To1');
     assert.deepEqual(rows(v),[1,0,4,false]);
     assert.equal(v.pvFirst,first);
     e.act('pvApply');
     assert.deepEqual(rows(v),[first,other,9,true]);
     assert.equal(v.pvVisible1&&v.pvVisible2,true);
     e.act('pvLift'+source,'pvEnd'+source,'pvMove'+source+'To'+(3-source));
     assert.deepEqual(rows(v),[other,first,9,true]);
     assert.equal(v.pvDrag,0);
     assert.equal(prefs.gtxap_plan_order,code);
     e.act('apPage4');
     assert.deepEqual(rows(v),[0,0,9,false]);
     e.act('apPage2','pvOpen2');
     assert.deepEqual(rows(v),[2,0,5,false]);
     assert.equal(v.pvVisible1,false);
     e.act('pvMove1To2','pvBack');
     assert.deepEqual(rows(v),[other,first,9,true]);
     e.act('pvRemoveMode2');
     assert.deepEqual(rows(v),[1,0,4,false]);
     e.act('pvMove1To2','pvRestoreMode2','apSave');
     assert.equal(prefs.gtxap_plan_first,other);
     assert.equal(prefs.gtxap_plan_order,other===1?123:213);
     assert(!Object.hasOwn(prefs,'gtxap_run'));
     const r=modal(prefs,all);
     assert.deepEqual(rows(r.scope),[other,first,9,true]);
     r.act('apStart');
     assert.equal(prefs.gtxap_run,1);
     assert.equal(prefs.gtxap_ship,other===1?1:8);
     assert.equal(prefs.gtxap_count,other===1?4:5);
     assert.equal(prefs.gtxap_plan_c29,1005);
     assert.equal(prefs.gtxap_plan_c11,1004);
   }
 }
 // The second visible row may not be pvEdit. Both have independent
 // ordering and quantities even when the first one has been re-ordered.
 const p={gtxap_plan_first:1,gtxap_plan_c11:1004,gtxap_plan_c14:2001,
          gtxap_plan_c27:1002,gtxap_plan_c21:2005};
 const r=modal(p,all),v=r.scope;
 assert.deepEqual(rows(v),[1,2,12,true]);
 r.act('pvMove21ToSeat1','pvMove14ToSeat1');
 assert.deepEqual([v.pvLive11,v.pvLive14,v.pvLive27,v.pvLive21],[2004,1001,2002,1005]);
 r.act('pvMove1To2','pvModify11');
 assert.deepEqual(rows(v),[1,0,5,false]);
 r.act('pvMove27ToSeat1','pvMove11ToSeat1');
 assert.deepEqual([v.pvLive11,v.pvLive14,v.pvLive27,v.pvLive21],[1004,2001,2002,1005]);
 r.act('pvBack');
 assert.deepEqual([v.pvLive11,v.pvLive14,v.pvLive27,v.pvLive21],[2004,1001,2002,1005]);
 assert.deepEqual(rows(v),[2,1,12,true]);
 r.act('pvOpen2','pvMove27ToSeat1','pvApply','apSave');
 assert.deepEqual([p.gtxap_plan_first,p.gtxap_plan_c14,p.gtxap_plan_c27,p.gtxap_plan_c21],[2,1001,1002,2005]);
 assert.equal(modal({gtxap_plan_first:2,gtxap_plan_order:333}).scope.pvOrder,213);
 r.act('pvRemoveMode2','pvOpen2','pvPick19');
 assert.equal(v.pvRemoved2,false);
 assert.equal(v.pvQty219,1);
}
// A cancelled edit restores that mode's amounts and order only. Choosing
// another card or changing the filters never moves the checkpoint.
{
  const cfg={gtxap_plan_first:1,gtxap_plan_c11:1002,gtxap_plan_c14:2003,gtxap_plan_c27:1004};
  const prior=JSON.stringify(cfg),e=modal(cfg,fleet.map(()=>true)),v=e.scope;
  assert.deepEqual([v.pvEdit,v.pvExpanded,v.pvSheet,v.pvFilterOpen],[1,false,false,false]);
  e.act('pvOpen1','pvModify11','pvIncrease','pvPick4',{pvInput:'44'},'pvMove14ToSeat1','pvToggleTier9');
  assert.deepEqual([v.pvSheet,v.pvLive11,v.pvLive14],[true,2003,1044]);
  e.act('pvMove2To1','pvBack');
  assert.deepEqual([v.pvSheet,v.pvLive11,v.pvLive14,v.pvLive27,v.pvOrder],[false,1002,2003,1004,123]);
  e.act('pvModify27','pvIncrease','pvApply');
  assert.deepEqual([v.pvEdit,v.pvSheet,v.pvLive27],[2,false,1005]);
  e.act('pvModify27','pvClear','pvBack');
  assert.equal(v.pvLive27,1005);
  e.act('pvOpen1','pvIncrease','pvOpen2','pvIncrease','pvBack');
  assert.deepEqual([v.pvLive11,v.pvLive27,v.pvSheet],[1003,1005,false]);
  e.act('pvRemoveMode1','pvOpen1','pvRestoreMode1','pvBack');
  assert.deepEqual([v.pvSum1,v.pvRemoved1,v.pvLive27],[0,true,1005]);
  e.act('pvRestoreMode1');
  assert.deepEqual([v.pvLive11,v.pvLive14,v.pvRemoved1,v.pvLive27],[1003,2003,false,1005]);
  assert.equal(JSON.stringify(cfg),prior);
}
// A player who owns only Kleber gets no event-battle wildcard. Editing
// either mode must not erase the card already saved in the other one.
{
  const roster=Array(6).fill(false).concat(true);
  const prefs={gtxap_plan_first:2};
  const editor=modal(prefs,roster);
  assert.equal(editor.act('pvOpen1').pvPoolSize,0);
  const co=editor.act('pvOpen2');
  assert.equal(co.pvHas9,true);
  assert.equal(co.pvHas3,true);
  assert.equal(co.pvPoolSize,2);
  editor.act('pvPick9','pvOpen1');
  assert.equal(editor.scope.pvHas9,false);
  assert.equal(editor.scope.pvRank29,1000);
  editor.act('apStart');
  assert.equal(prefs.gtxap_plan_c29,1001);
  assert.equal(prefs.gtxap_plan_c19,0);
}
const prefs={gtxap_guard:0,gtxap_count:6,gtxap_ship:2,gtxap_plan_first:1};
// Exhaust the original 18-ship availability space. The independent
// open-water section only depends on the row counts above it. Cross
// every new subset with every preceding group size and every co-op mask.
function *inventoryMasks(){
 for(let i=0;i<1<<legacy.length;i++)yield i;
 for(let a=0;a<=groups[0].length;a++)for(let b=0;b<=groups[1].length;b++)
 for(let g=1;g<16;g++)for(let k=0;k<8;k++){
   const cells=[...groups[0].slice(0,a),...groups[1].slice(0,b),
     ...coopOnly.filter((v,j)=>k&(1<<j)),...gunboats.filter((v,j)=>g&(1<<j))];
   yield cells.reduce((mask,id)=>mask|(1<<fleet.indexOf(id)),0);
 }
}
assert.equal(reveal.size,50);
for(const mode of [1,2])for(const mask of inventoryMasks()) {
  const owned=fleet.map((_,i)=>!!(mask&(1<<i)));
  const visible=fleet.filter((s,i)=>(mode===2||!coopOnly.includes(s))&&owned[i]);
  if(visible.length) visible.push(3);
  const ui=modal({},owned);
  const state=ui.act('pvOpen'+mode);
  const locations=new Map();
  let rows=0;
  for(const group of groups){
    const available=group.filter(slot=>visible.includes(slot));
    available.forEach((slot,i)=>locations.set(slot,rows+Math.floor(i/3)));
    rows+=Math.ceil(available.length/3);
  }
  assert.equal(state.pvPoolSize,visible.length);
  assert.equal(state.pvPoolRows,rows);
  const heights=[384,480,687,688,720,735,736,767,768,812,855,856,864,1080,4320];
  const sweep=mask<64||mask===(1<<fleet.length)-1;
  for(const h of (sweep ? heights:[heights[mask%heights.length]])) {
   for(const open of (sweep?[false,true]:[!!(mask%2)])){
    ui.act({stageHeight:h,pvFilterOpen:open});
    const limit=open?(h>=856?3:h>=768?2:1):(h>=736?3:h>=688?2:1);
    assert.equal(state.pvRowsShown,limit);
    assert.equal(state.pvViewHeight,limit*68);
    assert.equal(state.pvOverflow,rows>limit);
    const extents=groups.flatMap(g=>{
      const height=Math.ceil(g.filter(s=>visible.includes(s)).length/3)*68;
      return [height,height];
    });
    const view=limit*68;
    assert.deepEqual(pickerExtents.map(get=>get(state)),
      [view+48,view,rows*68,...extents,view+48].map(h=>h+'px'));
    const safeHeight=h<=720?h:Math.min(h,720+(h-720)*.75);
    assert.equal(state.pvSheetHeight,7+42+(open?92:0)+view+48+48);
    // Tab strip, horizontal mode cards, editor, heading, queue and footer.
    const body=56+64+state.pvSheetHeight+48+76+8+64;
    assert.ok(body*state.pvScale+64<=safeHeight,h);
    visible.forEach(slot=>{
      const row=reveal.get('pvModify'+mode+slot)(state);
      assert.equal(row,locations.get(slot));
      assert.equal(canReveal.get('pvModify'+mode+slot)(state),'pvFleetScrollToIndex');
      const start=Math.min(row,Math.max(0,rows-limit));
      assert.ok(row>=start && row+1<=start+limit);
    });
   }
  }
}
// Port 13699633, 1920 x 1083 at 125% UI scale. All except the second
// battleship were unlocked. Both sheets were blank despite a valid queue.
for(const mode of [1,2]){
  const sample=modal({gtxap_plan_first:1,gtxap_plan_c11:1001},fleet.map(s=>s!==2&&s!==8&&s!==9&&s<=15));
  const page=sample.act({stageWidth:1536,stageHeight:867},'pvOpen'+mode);
  assert.deepEqual([page.pvGroupSize1,page.pvGroupSize2,page.pvPoolRows,page.pvRowsShown],[4,7,6,3]);
  assert.equal(page.pvOverflow,true);
  assert.equal(page.pvHas3,true);
  assert.deepEqual(pickerExtents.map(get=>get(page)),[
    '252px','204px','408px','136px','136px','204px','204px','0px','0px','0px','0px','68px','68px','252px'
  ]);
  assert.equal(reveal.get('pvModify'+mode+'10')(page),1);
  assert.equal(reveal.get('pvModify'+mode+'12')(page),4);
  assert.equal(reveal.get('pvModify'+mode+'3')(page),5);
  assert.equal(page.pvQty11,1);
}
// Inventory updates change the live pool, never the plan: a ship that left
// the port keeps its seat and its count, marked until it is back. Merely
// losing/receiving an entity never writes a pref or starts a duty.
for(const mode of [1,2]){
  const prefs={gtxap_plan_first:mode,['gtxap_plan_c'+mode+'17']:1002,['gtxap_plan_c'+mode+'1']:2001};
  const prior=JSON.stringify(prefs);
  const {scope:v,act:change}=modal(prefs,fleet.map(s=>s===1||s===17));
  change('pvOpen'+mode);
  assert.equal(v.pvTotal,3);
  const marks=()=>[v['pvGone'+mode+'17'],v['pvGone'+mode+'1'],v['pvLost'+mode]];
  assert.deepEqual(marks(),[0,0,0]);
  change({apHas17:false}); // only locked, like a ship still in a battle
  assert.deepEqual([...marks(),v.pvTotal],[0,0,0,3]);
  change({apMine17:false,apHasFleet:true});
  assert.deepEqual([...marks(),v.pvTotal,v['pvRank'+mode+'17'],v['pvRank'+mode+'1'],v.pvShow17],[1,0,1,3,1000,2000,false]);
  assert.equal(v.apCanStart,true,'the other ship can still sail');
  change('pvModify'+mode+'17');
  assert.equal(v.pvFocused,true,'a marked card can still be changed or removed');
  change({apHas18:true,apMine18:true,apHas16:true,apMine16:true});
  assert.deepEqual([v.pvGroupSize1,v.pvTotal,v.pvPicker18,v.pvPicker16],[3,3,0,0]);
  change({apHas1:false,apMine1:false,apHas16:false,apMine16:false,apHas18:false,apMine18:false});
  assert.equal(v.pvHas3,false);
  assert.deepEqual([...marks(),v.pvTotal],[1,1,2,3]);
  assert.equal(v.apCanStart,false);
  assert.equal(JSON.stringify(prefs),prior);
  change({apHas17:true,apMine17:true,apHas1:true,apMine1:true});
  assert.deepEqual([...marks(),v.pvTotal,v.apCanStart],[0,0,0,3,true]);
  change({apCrew17:false}); // no commander: marked, and still sails
  assert.deepEqual([...marks(),v.pvTotal,v.apCanStart],[2,0,0,3,true]);
  change({apCrew17:true});
  change('pvModify'+mode+'17','pvClear');
  assert.deepEqual([v.pvTotal,v['pvRank'+mode+'1']],[1,1000]);
}
const changing=modal({},fleet.map(()=>true));
changing.act({stageHeight:720},'pvOpen1','pvPick3','pvIncrease','pvOpen2','pvPick1');
assert.equal(changing.scope.pvRowsShown,2);
assert.equal(changing.scope.pvOverflow,true);
changing.act({stageHeight:864});
assert.equal(changing.scope.pvRowsShown,3);
assert.equal(changing.scope.pvOverflow,true);
changing.act(Object.fromEntries(fleet.slice(2).flatMap(k=>[['apHas'+k,false],['apMine'+k,false]])));
assert.equal(changing.scope.pvPoolRows,2);
assert.equal(changing.scope.pvOverflow,false);
assert.deepEqual([changing.scope.pvTotal,changing.scope.pvFocus,changing.scope.pvEdit],[3,1,2]);
const {act,scope:s}=modal(prefs);
act('apPage2','pvOpen1','pvPick1','pvIncrease','pvIncrease','pvPick3',{pvInput:'4'});
assert.deepEqual([s.pvLive11,s.pvLive13,s.pvTotal],[1003,2004,7]);
act('pvOpen2','pvPick3','pvIncrease');
assert.deepEqual([s.pvQty23,s.pvTotal,s.pvRow1],[2,9,1]);
act('pvApply','pvLift2','pvEnd2','pvMove2To1');
assert.deepEqual([s.pvRow1,s.pvTotal,s.pvDrag],[2,9,0]);
act('pvLift13','pvMove13ToSeat1','pvEnd13');
assert.deepEqual([s.pvLive11,s.pvLive13,s.pvLive23],[2003,1004,1002]);
act('pvLift2','pvEnd2','pvLift11','pvEnd11');
assert.deepEqual([s.pvRow1,s.pvTotal,s.pvDrag],[2,9,0]);
assert(!handlers.has('pvMove11To23'));
act('pvOpen1','pvModify11',{pvInput:'888'},'pvModify13');
assert.deepEqual([s.pvLive11,s.pvLive13,s.pvTotal],[2888,1004,894]);
act('pvModify11',{pvInput:'3'},'pvModify13','pvClear');
assert.deepEqual([s.pvLive11,s.pvLive13,s.pvTotal],[1003,0,5]);
act('pvOpen2','pvPick1',{pvInput:'0'},'pvDecrease');
assert.equal(s.pvCount,1);
act({pvInput:'999'},'pvIncrease');
assert.equal(s.pvCount,999);
act('pvClear','apPage4','apTglLogin','apPage2','apSave');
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
reload.act('pvOpen1','pvModify11','pvIncrease','pvRemoveMode2');
assert.equal(reload.scope.pvTotal,4);
reload.act('pvDecrease');
assert.equal(reload.scope.pvSum2,0);
assert(reload.scope.apCanStart);
reload.act('apSave');
assert.deepEqual([prefs.gtxap_ship,prefs.gtxap_count,prefs.gtxap_login],[1,3,1]);
assert(!Object.hasOwn(prefs,'gtxap_run'));
reload.act('pvRemoveMode1','apSave');
assert.equal(modal(prefs).scope.pvTotal,0);
assert.equal(prefs.gtxap_login,0);
for (const ship of [0,1,2,3,4,5,6,9,10,11,12,13,14,15,16,17,20,21,22,23,24,25]){
  const before={gtxap_ship:ship,gtxap_count:7,gtxap_guard:1,gtxap_exit:1};
  const mig=modal(before,fleet.map(()=>true));
  assert.deepEqual([mig.scope.apPlan,mig.scope.apCanStart,mig.scope.apDCount,mig.scope.apDShip],[true,true,7,ship]);
  mig.act('apPage4','apTglExit','apSave');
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
  u.act('apPage4','apBox1');
  assert.equal(u.scope.apDBox,3);
  u.act('apTglCollect','apBox'+n);
  assert.equal(u.scope.apDCollect,true);
  u.act('apPage2','apBox'+(n%4+1));
  assert.equal(u.scope.apDBox,n);
  u.act('apPage4');
  assert.equal(config.gtxap_plan_box,undefined);
  u.act('apSave');
  assert.equal(config.gtxap_plan_box,n);
  assert.equal(config.gtxap_plan_collect,1);
  const reopened=modal(config,[true,true,true,true,true,true]);
  assert.equal(reopened.scope.apDCollect,true);
  assert.equal(reopened.scope.apDBox,n);
  reopened.act('apPage4','apTglCollect','apStart');
  assert.equal(config.gtxap_plan_box,n);
  assert.equal(config.gtxap_plan_collect,0);
}
const three={gtxap_plan_c11:1008,gtxap_plan_c12:2005,gtxap_plan_c13:3002};
let gap=modal(three,[false,true]).scope;
assert.deepEqual([gap.pvLive11,gap.pvLive12,gap.pvLive13,gap.pvTotal],[1008,2005,3002,15]);
assert.deepEqual([gap.pvGone11,gap.pvGone12,gap.pvGone13,gap.pvLost1],[1,0,0,1],'any ship still has one');
gap=modal(three,[false,false]).scope;
assert.deepEqual([gap.pvTotal,gap.pvLost1,gap.apCanStart],[15,3,false]);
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
  assert(b.pvScale>0 && b.pvScale<=1 && 924*b.pvScale<=width && 792*b.pvScale<=height);
  if (width>=1024 && height>=856) assert.equal(b.pvScale,1);
  d.act('pvModify12','pvEarlier','pvEarlier');
  assert.deepEqual([b.pvIndex,b.pvLive12,b.pvLive11,b.pvLive13],[1000,1005,2008,3002]);
  d.act('pvLater','pvLater','pvLater');
  assert.deepEqual([b.pvLive11,b.pvLive12,b.pvLive13,b.pvTotal],[1008,3005,2002,15]);
  d.act('pvOpen2','pvPick3','pvOpen1','pvModify13','pvEarlier','pvLater');
  assert.deepEqual([b.pvLive11,b.pvLive12,b.pvLive13,b.pvLive23],[1008,3005,2002,1001]);
}
