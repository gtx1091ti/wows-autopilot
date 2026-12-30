'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {loadBallisticLine}=require('../wows_autopilot/ballistic_line.js');
const {stableDistantView}=require('../wows_autopilot/engagement_line.js');
const {chooseFocus}=require('../wows_autopilot/target_priority.js');

function fixture([x,n,ax,an,bx,bn]){
  const lineOfFire=loadBallisticLine('14_atlantic');
  const origin={x,n},points=[{x:ax,n:an},{x:bx,n:bn}];
  const lineReview=new Map(points.map((point,id)=>{
    const {clear,clearanceM}=lineOfFire.arc(origin,point);
    return [id,{origin,point,blocked:!clear,clearanceM,projected:true,readySeconds:19,seconds:28}];
  }));
  const rank=[1,0].filter(id=>!lineReview.get(id).blocked).map(id=>({
    id,kind:'Battleship',tier:0,healthKnown:true,rangeKm:id?15.9:18.7,
    salvosToKill:id?21:75,threat:id?.693:.572,value:id?.171:.041,shootable:true}));
  const obs={lineOfFire,lineReview,secondaryRangeKm:12.5};
  const choice=chooseFocus(rank,0,80,77);
  return {obs,choice};
}

const atlantic836=[19.645095,12.971604,2.871678,5.342872,5.456776,7.813835];
const alongRidge=(([x,n,u,v,a,b],dn)=>[x,n,u,v,a,b-dn]);
test('Atlantic: the former distant challenger is behind the scene ridge',()=>{
  for(const coords of [atlantic836,[19.690287,12.970812,2.881521,5.384709,5.580311,7.721735],
                                 [19.708801,12.968426,2.866999,5.359149,5.681837,7.660125]]){
    const {obs,choice}=fixture(coords);
    assert.equal(obs.lineReview.get(0).blocked,false);
    assert(obs.lineReview.get(1).clearanceM< -90);
    assert.equal(choice.focus,0);
  }
});
test('Atlantic: long-window ridge sensitivity affects voluntary changes only',()=>{
  // The same origins and held contacts, with a challenger just clear
  // of the southern lip of the island at the corrected scene heights.
  for(const coords of [alongRidge(atlantic836,.71),alongRidge([19.690287,12.970812,2.881521,5.384709,5.580311,7.721735],.57),
                                 alongRidge([19.708801,12.968426,2.866999,5.359149,5.681837,7.660125],.46)]){
    const {obs,choice}=fixture(coords);
    assert.equal(choice.focus,1);
    const proof=stableDistantView(choice,obs,27);
    assert(proof.challenger>=proof.held&&proof.challenger>0);
    assert.equal(obs.lineReview.get(1).blocked,false);
  }
  const {obs,choice}=fixture(alongRidge([19.429386,13.164549,2.715764,5.095123,5.628296,7.68213],.6));
  assert(obs.lineReview.get(0).blocked);
  assert.equal(choice.focus,1);
  assert.equal(stableDistantView(choice,obs,27),null);
});

test('no special handling for near contacts, imminent views, other types or unknown maps',()=>{
  const {obs,choice}=fixture(alongRidge(atlantic836,.71));
  assert(stableDistantView(choice,obs,27));
  for(const patch of [{rangeKm:10},{salvosToKill:1},{kind:'Cruiser'},{tier:1},{shootable:false}]){
    assert.equal(stableDistantView({...choice,top:{...choice.top,...patch}},obs,27),null);
  }
  for(const patch of [{readySeconds:4},{seconds:12},{projected:false},{blocked:true},{courseUncertain:true}]){
    const lineReview=new Map(obs.lineReview);
    lineReview.set(0,{...lineReview.get(0),...patch});
    assert.equal(stableDistantView(choice,{...obs,lineReview},27),null);
  }
  for(const arc of [null,()=>null,()=>({clear:true})]){
    assert.equal(stableDistantView(choice,{...obs,lineOfFire:{arc}},27),null);
  }
});
