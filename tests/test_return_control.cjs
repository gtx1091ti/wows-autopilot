'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const T=require('../wows_autopilot/sustained_tactics');
const {batteryWindow,retainsWindow,nextSalvo,recoveringExit}=require('../wows_autopilot/engagement_course');

test('Canada 589: the forward pair due in ten seconds cannot veto a checked base crossing by itself',()=>{
  const {keepsTransitGuns}=require('../wows_autopilot/engagement_space');
  const a={first:0,count:4,best:12,at:10.5,opportunities:[{t:0,guns:4},{t:10.5,guns:12}]};
  const b={first:0,count:4,best:4,at:0,opportunities:[{t:0,guns:4}]};
  const obs={own:{x:0,n:0},secondaryRangeKm:12.5,homeApproach:{base:{x:-16,n:3}},
    combatProfile:{solver:'secondary_surface'}};
  const target={id:'rear',x:0,n:-16};
  assert.ok(keepsTransitGuns(obs,target,a,b));
  assert.ok(!keepsTransitGuns({...obs,homeApproach:null},target,a,b));
  assert.ok(!keepsTransitGuns({...obs,trainedTarget:target.id},target,a,b));
  assert.ok(!keepsTransitGuns(obs,{...target,n:-12},a,b));
  assert.ok(!keepsTransitGuns(obs,target,a,null));
  assert.ok(!keepsTransitGuns(obs,target,a,{...b,first:null}));
  assert.ok(!keepsTransitGuns(obs,target,{...a,opportunities:[{t:0,guns:4},{t:2,guns:12}]},b));
  assert.ok(!keepsTransitGuns({...obs,combatProfile:{solver:'open_water_gunnery'}},target,a,b));
});

test('Sea of Hope 672: measure guns at the original deadlines even if a spare could fire earlier',()=>{
  const a={first:11,count:8,best:12,at:13};
  const b={first:7.5,count:4,best:12,at:13,
    opportunities:[{t:7.5,guns:4},{t:8,guns:8},{t:13,guns:12}]};
  assert.ok(retainsWindow(a,b));
  for(const opportunities of [[],[{t:7.5,guns:4}],[{t:12,guns:8}]]){
    assert.ok(!retainsWindow(a,{...b,opportunities}));
  }
  const ready={first:.5,count:8,best:12,at:5.5,opportunities:[{t:.5,guns:8},{t:5.5,guns:12}]};
  const later={first:.5,count:8,best:12,at:6.5};
  assert.ok(!nextSalvo(ready,later,null));
  assert.ok(nextSalvo(ready,later,true));
  assert.ok(!nextSalvo(ready,{...later,first:1.5},true));
  assert.ok(!nextSalvo({...ready,at:2.5,opportunities:[{t:.5,guns:8},{t:2.5,guns:12}]},later,true));
});

test('a turning hull cannot create a two degree per second cap or grant free traverse',()=>{
  const mount={base:0,rotationSpeedDegS:7.2,barrels:4,sector:[0,0],dead:[]};
  for(const direction of [-1,1]){
    const m={mounts:[mount]},e={x:0,n:10,speed:0,h:0};
    const obs={now:60,bank:[{yaw:0,readyAt:60.5}],mainRangeKm:16,lineOfFire:{mainClear:()=>true}};
    const poses=[[0,0,0],[0,0,direction*2.7]];
    const slow={mounts:[{...mount,rotationSpeedDegS:2}]};
    assert.equal(batteryWindow(obs,m,e,poses).first,.5);
    assert.equal(batteryWindow(obs,slow,e,poses).first,null);
    assert.equal(obs.bank[0].yaw,0);
    const bank=[{yaw:179*direction,readyAt:60}];
    T.trackBank(m,bank,179*direction,-179*direction,.5);
    assert.ok(Math.abs(T.signed(bank[0].yaw+179*direction))<1);
    const before=bank[0].yaw;
    T.trackBank(m,bank,150,80,.5);
    assert.ok(Math.abs(bank[0].yaw-before)<=mount.rotationSpeedDegS*.5+1e-8);
  }
});

test('a powered re-entry must recover the lost distance and retain a usable outlet',()=>{
  const intent={sustained:12.5,detached:true,radius:.9};
  const a={minShip:9,score:1,dist:21,gain:-4.7,finalRangeGain:-1.5,away:.8,
    gap:.4,margin:.061,gun:.7,lateGun:.5,sec:0,lateSide:0};
  const b={...a,dist:16.2,gain:-.14,finalRangeGain:.77,closing:true,end:{speed:36},
    gap:.07,away:0,gun:.98,lateGun:1,arrivalReturn:{advantage:.06,base:{fire:.69},next:{fire:1.1}}};
  assert.ok(recoveringExit(b,a,intent));
  for(const patch of [{gap:.06},{unknown:true},{closing:false},{finalRangeGain:.1},
     {arrivalReturn:null},{dead:true},{gun:.4},{lateGun:0},{end:{speed:0}}])
    assert.ok(!recoveringExit({...b,...patch},a,intent));
  assert.ok(!recoveringExit(b,{...a,lateSide:1},intent));
  assert.ok(!recoveringExit(b,a,{...intent,detached:false}));
});

test('a narrow exit needs a full forward continuation beyond the pinch and a verified swept hull',()=>{
  const controls={gear:4,rudder:0,axis:.2,interval:.5,independent:true,wait:0};
  const state={x:0,n:0,h:0,speed:25};
  const physics={step(s,g,r,dt){return {...s,n:s.n+.08*dt};}};
  const water=s=>s.n>.3&&s.n<.9?.148:.72;
  const run=patch=>T.escapeFrom(state,{trackingKm:.061,manoeuvreKm:.34,
    terrainGap:water,pixelSweep:(a,b)=>Math.min(water(a),water(b))-.02,...patch},physics,null,controls);
  const good=run({});
  assert.ok(good.viable&&good.through&&good.minimum>=.061&&good.openGap>=.2);
  for(const patch of [{pixelSweep:null},{pixelSweep:()=>null},{pixelSweep:()=>.03},
     {trackingKm:.16},{terrainGap:p=>p.n>.3?.02:.6},
     {terrainGap:p=>p.n>.3?.145:.6,pixelSweep:()=>.125}])
    assert.equal(run(patch).viable,false);
});
