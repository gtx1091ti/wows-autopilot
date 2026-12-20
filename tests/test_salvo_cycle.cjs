'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {flight,dispersion,gunFor,sectorGap,plate}=require('../wows_autopilot/gunnery');
const {firingPasses,bindSalvos,timeFactor,impactExposure,closingFork,powerSchedule,controlFrontier,
  opportunity,projectedRoom}=require('../wows_autopilot/salvo_cycle');
const {destroyerPriority,pressure}=require('../wows_autopilot/sustained_tactics');
const {incomingLine,reviewIncoming}=require('../wows_autopilot/incoming_fire');
const {fireForecast,windowChoice,FiringLineReview}=require('../wows_autopilot/firing_position');
const self={h:0,x:0,n:0,speed:27};
const target={x:0,n:8,h:90,active:true,visible:true,kind:'Battleship',speed:15,yaw:0,
  id:'A',parameterId:4181669840,profile:{binding:{kind:'Battleship'},main:1,brawl:0,range:19,closeRange:7}};
const log=(ids,age=2)=>({state:'observed',clock:30,lag:.1,shells:[],sources:[
  {id:'A',parameterId:4181669840,mounts:3,baseReload:25,fired:ids.map(index=>({index,age,interval:25}))}]});
function bind(o,e=target){
  return bindSalvos({now:30,own:self,enemies:[e],salvoObservation:o});
}
test('bound HE and AP have separate game mechanics even on identical trajectories',()=>{
  const gun=gunFor(4181669840,4238328784);
  const ap=flight(4238328784,8),he=flight(4237280208,8);
  assert.equal(ap.seconds,3.885);
  assert.equal(he.seconds,ap.seconds);
  assert.equal(he.penetration,95);
  assert.ok(ap.penetration>540&&ap.penetration<550);
  assert.equal(plate(4238328784,ap,100,70).ricochet,1);
  assert.equal(plate(4237280208,he,90,70).pass,1);
  assert.equal(plate(4237280208,he,100,0).pass,0);
  assert.equal(gunFor(4181669840,0),undefined);
  assert.equal(flight(0,8),null);
  assert.equal(flight(4238328784,-1),null);
  assert.equal(flight(4238328784,1000),null);
  const shape=dispersion(gun,8);
  assert.equal(shape.horizontal,140);
  assert.ok(shape.vertical<shape.horizontal&&shape.vertical>60);
  assert.equal(shape.sigma,1.85);
});
test('partial fire protects only the observed mount, with no access to a server reload timer',()=>{
  const single=bind(log([2])),all=bind(log([0,1,2]));
  const a=single.enemies[0].fireCycle,b=all.enemies[0].fireCycle;
  assert.equal(a.guardIn,0);
  assert.equal(timeFactor(a),.75);
  assert.equal(timeFactor(b),.25);
  assert.equal(timeFactor(b,b.guardIn),1);
  assert.ok(b.guardIn>16&&b.guardIn<19);
  assert.equal(all.salvoReview.serverTimersKnown,false);
  assert.equal(bind(log([0,1,2],22)).enemies[0].fireWeight,1);
  assert.equal(timeFactor(null),1);
});
test('unknown, stale, hidden and ambiguous fire observations grant no quiet interval',()=>{
  for(const o of [log([0,0]),log([-1]),log([3]),log([0],-1),log([0],25),
     {...log([0]),state:'stale'},{...log([1]),lag:1.51},{...log([0]),clock:30.1}]){
    assert.equal(bind(o).enemies[0].fireCycle,undefined);
  }
  const other={...target,parameterId:1};
  assert.equal(bind(log([0]),other).enemies[0].fireCycle,undefined);
  assert.equal(bind(log([0]),{...target,visible:false}).enemies[0].fireCycle,undefined);
  assert.equal(sectorGap(123,0,3,0),0);
  assert.equal(sectorGap(4181669840,0,4,180),0);
});
test('a masked mount is not counted as fired and a beam presentation immediately reopens it',()=>{
  const end={...target,h:180,motionEstimate:{speedIsMeasured:true}};
  const r=bind(log([0,1]),end);
  assert.equal(r.salvoReview.sources[0].observed,2);
  assert.deepEqual(r.salvoReview.sources[0].masked,[2]);
  assert.ok(r.enemies[0].fireCycle.guardIn>0&&r.enemies[0].fireCycle.guardIn<=12);
  assert.equal(bind(log([0,1]),{...end,h:90}).enemies[0].fireCycle.guardIn,0);
});
test('translate native impact coordinates once, exclude expired and implausible rays',()=>{
  const s={source:'A',eta:4,x:7,n:-2,ux:0,un:-1,heightM:0,ammo:4238328784,travelKm:8};
  const r=bind({...log([0]),nativeOwnKm:[7,-2],shells:[s,{...s,eta:0},{...s,ux:1},{...s,x:40}]});
  assert.equal(r.impacts.size,1);
  const p=r.impacts.get(8);
  assert.equal(p.length,1);
  assert.equal(p[0].x,0);assert.equal(p[0].n,0);
  assert.ok(impactExposure(p,self)>.9);
  assert.ok(impactExposure(p,{...self,x:.35})<.01);
  assert.ok(impactExposure([{...p[0],heightM:300}],self)<.01);
  assert.equal(impactExposure(null,self),0);
});
test('two simultaneous closing bearings and an opening observer require different space',()=>{
  const a={...target,x:5.5,n:7,h:210,speed:24},b={...a,x:-5.5,h:150,id:'B'};
  assert.deepEqual(closingFork(self,[a,b],8),['A','B']);
  assert.deepEqual(closingFork(self,[a,{...b,h:330}],8),[]);
  assert.deepEqual(closingFork(self,[a,{...b,x:3}],8),[]);
  assert.ok(projectedRoom(self,[{...a,x:0,h:180}],.9,50)<0);
  assert.ok(projectedRoom(self,[{...a,x:0,h:0}],.9,50)>3);
});
test('room is bought only with validated forward courses and never overrides incoming torpedoes',()=>{
  const row=(gear,room,pass=0)=>({combo:{gear},maxDualBeamRun:0,closeTorpedoExposureSeconds:0,
    earlyMinTorpedoKm:Infinity,minimumBeamDistance:10,flightExposure:0,earlyBeamSeconds:0,
    exitSpeed:22,armedPass:pass,escapeRoom:room});
  const routes=[row(0,-1),row(2,1.3),row(4,4,4),{...row(4,6),collision:1}];
  const w={converging:true,cruise:30,radius:.9,rivals:['A','B']};
  assert.deepEqual(controlFrontier(routes,{own:self}, {...w}),[routes[1]]);
  assert.deepEqual(controlFrontier(routes,{own:self}, {...w,fork:['A','B']}),[routes[2]]);
  for(const obs of [{torpedoes:[{}]},{unresolvedTorpedoCount:1},{grounded:true},{lineSearch:{urgent:true}}])
    assert.equal(controlFrontier(routes,{own:self,...obs},{...w}),routes);
});
test('near crossing distinguishes a turret catching up and one meeting the same target',()=>{
  const {crossingWindow,salvoReadiness}=require('../wows_autopilot/sustained_tactics');
  const gun={barrels:2,base:0,sector:[-130,130],dead:[],rotationSpeedDegS:6};
  const obs={own:{x:0,n:0,h:0},now:0,applied:{gear:1,rudder:0},combatProfile:{},bank:[{yaw:-10,readyAt:0}]};
  const window=(h,speedIsMeasured=true)=>crossingWindow({mounts:[gun]},{step:q=>q},obs,
    {x:0,n:1.2,h,speed:30,motionEstimate:{speedIsMeasured}});
  assert.equal(window(90,false),null);
  assert.ok(window(90).at>=5);
  assert.ok(window(270).at<=1);
  assert.equal(obs.bank[0].yaw,-10);
  const g={yaw:0,readyAt:0},other={yaw:-10,readyAt:0};
  const near=b=>salvoReadiness({mounts:[gun,gun]},[g,b],0,0,2,true);
  assert.equal(near(other).canFire,true);
  assert.equal(near({...other,yaw:0,readyAt:1.5}).canFire,false);
  assert.equal(near({...other,yaw:0,readyAt:2.5}).canFire,true);
});

test('the first leg spends only time until a verified ready window, never a new timer',()=>{
  const scene={own:self,enemies:[target,{...target,id:'B',x:4}],bank:[{readyAt:15}],now:10,secondaryRangeKm:12};
  const w={converging:true,rivals:['A','B'],cruise:30,helm:7};
  const primary={combo:{mode:'track',gear:3,side:1,angle:38,target:'A'},firstUseful:5,initialTargetDistance:8,
    earlyMinTorpedoKm:Infinity,escapeRoom:.1,earlyBeamSeconds:0};
  const exit={...primary,combo:{...primary.combo,side:-1,angle:142},escapeRoom:3,minimumBeamDistance:7,maxDualBeamRun:0};
  scene.commitment={...primary.combo};
  const passes=firingPasses(scene,w,[primary,exit]);
  assert.equal(passes.length,1);
  assert.equal(passes[0].turn.after,5);
  assert.equal(passes[0].turn.follow,exit.combo);
  for(const sceneDelta of [{now:15},{commitment:{mode:'heading',heading:251}},{commitment:exit.combo},{torpedoes:[{}]},{unresolvedTorpedoCount:2},{lineSearch:{urgent:true}}])
    assert.deepEqual(firingPasses({...scene,...sceneDelta},w,[primary,exit]),[]);
  assert.deepEqual(firingPasses(scene,w,[primary,{...exit,collision:1}]),[]);
});

test('bound incoming fast path agrees with minimum clearance for both surface roles',()=>{
  const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
  let k=23931;
  const position=()=>((k=k*16807%2147483647)/2147483647-.5)*27;
  for(const map of ['14_ATLANTIC','38_CANADA','54_FAROE']){
    const grid=loadBallisticLine(map);
    let clear=0,blocked=0;
    for(let i=0;i<500;i++){
      const source={...target,x:position(),n:position()};
      const own={...self,x:position(),n:position()};
      const coast=t=>({x:own.x+t*.04,n:own.n-t*.006});
      const ref=grid.incoming(source,own,coast);
      const fast=grid.incoming(source,own,coast,true);
      assert.equal(fast?.clear,ref?.clear);
      if(ref?.clear)clear++;else if(ref)blocked++;
    }
    assert.ok(clear>50&&blocked>10);
  }
});

test('the selected output subject cannot shorten the defensive distance to another ship',()=>{
  const model={motion:{propulsion:{max_forward:30},turning_radius_km:.9,rudder_rate_per_second:.125}};
  const battleship={...target,h:180,speed:25,n:7.4};
  const small={...target,id:'D',kind:'Destroyer',x:2,n:3};
  const scene={own:self,enemies:[battleship,small],engagementLine:{},combatProfile:{role:'secondary_battleship'},
    secondaryRangeKnown:true,secondaryRangeKm:12.5};
  const routes=[-1,2].map(escapeRoom=>({combo:{gear:4},escapeRoom,earlyMinTorpedoKm:8,
    earlyBeamSeconds:0,maxDualBeamRun:0,closeTorpedoExposureSeconds:0,exitSpeed:23,
    flightExposure:0,armedPass:0,minimumBeamDistance:8}));
  for(const chosen of ['A','D']){
    const obs={...scene,lineSearch:{chosen}};
    const w=opportunity(obs,model,{step:s=>s},{bow:38,stern:144});
    assert.equal(w.converging,true);
    assert.equal(w.rivalDistance,7.4);
    assert.equal(controlFrontier(routes,obs,w),routes);
  }
});

test('a second close battleship cannot borrow the primary target reload',()=>{
  const model={motion:{propulsion:{max_forward:30},turning_radius_km:.9,rudder_rate_per_second:.125}};
  const one=bind(log([0,1,2])),obs={...one,combatProfile:{role:'secondary_battleship'},
    lineSearch:{chosen:'A'},secondaryRangeKm:12.5,secondaryRangeKnown:true,engagementLine:{}};
  const check=o=>opportunity(o,model,{step:x=>x},{bow:37,stern:143});
  assert.ok(check(obs).window>0);
  const both={...obs,enemies:[...one.enemies,{...target,id:'B',x:2}]};
  assert.equal(check(both).window,0);
  assert.equal(check({...both,lineSearch:{chosen:'B'}}).window,0);
  const start={own:{...self,speed:14},applied:{gear:2,rudder:0}};
  const motion={step:(s,g)=>({...s,speed:s.speed+Math.max(0,g-2)*.25})};
  const w={...check(obs),window:2,match:2};
  assert.equal(powerSchedule(start,w,motion,.5).gear,4);
  assert.equal(powerSchedule(start,{...w,window:22},motion,.5).gear,2);
});
test('incoming line is specific to the enemy gun and the forecast pose, never the output subject',()=>{
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const p={own:self,enemies:[target],combatProfile:{role},applied:{gear:4,rudder:0}};
    const ballistic={incoming:(_e,own)=>({clear:own.x>1})};
    const o=reviewIncoming(p,ballistic,{}),e=o.enemies[0];
    assert.equal(pressure(self,[e]).total,0);
    assert.equal(incomingLine(o,e,self),false);
    assert.equal(incomingLine(o,e,{...self,x:2}),true);
    assert.equal(incomingLine({...o,commitment:{target:'B'}},e,{...self,x:2}),true);
    assert.equal(incomingLine(reviewIncoming(p,{incoming:()=>null},{}),e,{...self,x:2}),true);
  }
});
test('Atlantic 498: a missed DD window cannot hijack guns from the earlier nearby subject',()=>{
  const current={id:'45534',rangeKm:3.99,bandLimitKm:6.49,shootable:true};
  const dd={id:'45532',rangeKm:9.81};
  const obs={engagementLine:{engagementSubject:current.id,targetPriority:{ranking:[current]}},
    lineReview:new Map([[current.id,{readySeconds:7,seconds:8.63,blocked:false}],
        [dd.id,{readySeconds:15,seconds:18.82,blocked:false}]])};
  assert.equal(destroyerPriority(obs,[dd]).selected,undefined);
  assert.equal(destroyerPriority(obs,[dd],dd).selected,dd.id);
  assert.equal(destroyerPriority(obs,[{...dd,rangeKm:5}]).selected,dd.id);
  assert.equal(destroyerPriority(obs,[{...dd,closeTorpedoThreat:true}]).selected,dd.id);
  obs.lineReview.get(dd.id).seconds=7;
  assert.equal(destroyerPriority(obs,[dd]).selected,dd.id);
});
test('reevaluate a short opening with turret slew plus flight and no cached occlusion',()=>{
  const m={speedIsMeasured:true,headingDeg:90,eastKmPerSecond:.05,northKmPerSecond:0};
  const e={...target,motionEstimate:m},r=new FiringLineReview();
  const line={flightSeconds:()=>4,arc:(_a,b)=>({source:'shell_arc_terrain_boxes',clear:b.x<.6})};
  const refresh=t=>r.update(0,self,[e],line,20,fireForecast,()=>({wait:t,origin:self}));
  refresh(10);assert.equal(r.current.get('A').blocked,true);
  refresh(1);assert.equal(r.current.get('A').blocked,false);
  assert.equal(fireForecast({...e,motionEstimate:{}}),null);
  const transient={id:'X',rangeKm:10},preferred={id:'Y',rangeKm:10};
  const candidates=[transient,preferred],live=new Map([['X',{window:{stable:false}}]]);
  assert.deepEqual(windowChoice(candidates,live),[preferred]);
  assert.deepEqual(windowChoice([transient],live),[transient]);
});
