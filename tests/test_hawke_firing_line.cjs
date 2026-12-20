'use strict';
const assert=require('node:assert/strict'),test=require('node:test');
const {FiringLineReview,impactHeight}=require('../wows_autopilot/firing_position');
const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
const {opportunity}=require('../wows_autopilot/salvo_cycle');
const line=loadBallisticLine('28_naval_mission',undefined,null,4255105360);
const hawke={id:'BB',kind:'Battleship',active:true,visible:true,h:114.61,profile:{binding:{deckHeightM:9.3}}};
const weapon={mainAmmo:'AP',combatProfile:{role:'secondary_battleship'}};
test('28_naval_mission: Hawke frame 774 uses the same unshifted aim line above the ridge',()=>{
  const a={x:9.295482186305982,n:-14.059004575200495};
  const b={x:3.900422262549167,n:-3.49107314313266};
  const review=new FiringLineReview();
  review.update(1,a,[{...hawke,...b}],line,20.5,null,null,weapon);
  const r=review.current.get(hawke.id);
  assert.deepEqual(r.point,b);
  assert.ok(Math.abs(r.endM-28.2)<.01);
  assert.ok(r.clearanceM>27&&r.clearanceM<28);
  assert.equal(r.blocked,false);
  // Identical x/z must not retrieve the cached elevated ray at sea level.
  const water=line.arc(a,b,0);
  assert.ok(water.clearanceM<1);
  assert.equal(line.arc(a,b,28.2).clearanceM,r.clearanceM);
  const c={x:9.348035805954835,n:-13.468842283899297};
  const d={x:3.3325674564152132,n:-3.212063807033865};
  assert.equal(line.arc(c,d,28.2).clear,false);
});
test('coastal limits count even when both grid crossings are at sea level',()=>{
  const {surfaceClearance}=require('../wows_autopilot/terrain_columns');
  const grid={lowerKm:0,cellKm:1,size:16,tile:16,side:1,rawPerUnit:.01,
    cells:new Uint16Array(256),peaks:[20]};
  grid.cells[7*16+7]=20;
  const ray=(a,b,h)=>surfaceClearance(grid,a,b,Math.hypot(a.x-b.x,a.n-b.n),h,30,1);
  // The ray clips one bilinear corner from t=.4 to t=.6. Terrain is
  // positive inside, and the descending shot is lowest at the far end.
  const a={x:5.5,n:8},b={x:8,n:5.5};
  assert.ok(Math.abs(ray(a,b,t=>20-15*t).clearanceM-11)<1e-8);
  assert.ok(Math.abs(ray(b,a,t=>5+15*t).clearanceM-11)<1e-8);
  assert.equal(ray({x:5.5,n:6.5},{x:8,n:6.5},t=>20-15*t).clearanceM,Infinity);
  assert.equal(ray({x:6.5,n:5.5},{x:6.5,n:8},t=>20-15*t).clearanceM,Infinity);
  assert.ok(ray(a,b,()=>.1).clearanceM<0);
});

test('aim height depends on ammunition, role, deck and expected aspect, never the ship ID',()=>{
  const a={x:0,n:0},b={x:0,n:12};
  assert.ok(Math.abs(impactHeight(hawke,a,b,180,weapon)-28.2)<.001);
  assert.equal(impactHeight(hawke,a,b,90,weapon),1.44);
  assert.ok(Math.abs(impactHeight(hawke,a,{x:0,n:19},90,weapon)-7.8)<.001);
  assert.equal(impactHeight({...hawke,profile:null},a,b,0,weapon),0);
  assert.equal(impactHeight(hawke,a,b,90,{}),0);
  const he={mainAmmo:'HE',combatProfile:{role:'secondary_cruiser'}};
  assert.ok(impactHeight(hawke,a,b,90,he)>15);
});
test('a temporary secondary boost cannot delay turning back when a slower pursuer falls behind',()=>{
  const model={motion:{propulsion:{max_forward:30},turning_radius_km:.91,rudder_rate_per_second:.14}};
  const own={x:0,n:0,h:0,speed:16},r=12.31;
  const enemy={...hawke,h:330,speed:3,x:r*.5,n:-r*Math.sqrt(.75),profile:{range:20}};
  const obs={own,enemies:[enemy],combatProfile:weapon.combatProfile,engagementLine:{},
    lineSearch:{chosen:'BB'},secondaryRangeKnown:true,secondaryRangeKm:15.06,sustainedSecondaryRangeKm:12.5};
  const run=o=>opportunity(o,model,{step:s=>({...s,speed:s.speed+.4})},{bow:38,stern:144});
  const w=run(obs);
  assert.equal(w.returnDue,true);
  assert.equal(w.sustainedSecondaryRangeKm,12.5);
  assert.equal(run({...obs,sustainedSecondaryRangeKm:15.06}).returnDue,false);
  assert.equal(run({...obs,enemies:[{...enemy,speed:22}]}).returnDue,false);
  assert.equal(run({...obs,torpedoes:[{}]}).returnDue,undefined);
});
