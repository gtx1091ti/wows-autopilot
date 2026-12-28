'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {prepareExchange,maskedAtRelease,jointReserve,turnPass}=require('../wows_autopilot/exchange_clock');
const {batteryOutput}=require('../wows_autopilot/engagement_course');
const {receptionReserve}=require('../wows_autopilot/battery_cover');
const {battery}=require('../wows_autopilot/fleet_weapons');
const {allocateSecondary}=require('../wows_autopilot/secondary_battery');
const roles=require('../assets/fleet/roles.json').roles;
const hull={axis:.23,beam:.03};

test('eligible recipients share actual mounts, including the opposite bank, for all secondary ships',()=>{
  for(const g of Object.values(roles))if(g.solver==='secondary_surface')for(const id of g.ships){
    const kit=battery(id).secondary;
    const own={x:0,n:0,h:0},e={x:8,n:0,id:'E',visible:true,active:true};
    const w={...e,x:-8,id:'W'},other={...e,id:'N',x:9};
    const planner={secondaryAllocator:(a,q,goal,ignored,test)=>
      allocateSecondary(kit,a,q,{rangeKm:12.5,priorityTargetId:goal,canEngage:test})};
    const compute=(q,clear=()=>true)=>batteryOutput(planner,own,q,'E',clear,t=>t===w?2:1);
    const left=compute([w]),right=compute([e]),extra=compute([e,other]),both=compute([e,w,other]);
    assert.ok(right.total>0&&left.total>0);
    assert.equal(right.total,extra.total);
    assert.ok(both.total>right.total&&both.total<=right.total+left.total+1e-8);
    assert.ok(both.weighted>both.total);
    assert.equal(compute([e,w],(_,t)=>t.id==='E').weighted,right.weighted);
    assert.equal(compute([e,{...w,visible:false}]).total,right.total);
  }
});

test('rebuilding at 13 s cannot refund the speed missing at a possible 4 s reception',()=>{
  const ref={points:Array.from({length:33},()=>({speed:22}))},w={cruise:46,helm:4.4};
  const path={points:ref.points.map((p,i)=>({speed:i>=7&&i<18?15:22}))};
  const sample=(release,cost)=>({arrival:release+4,release,cost,clear:true});
  const view={poses:[sample(0,.24),sample(9,.27)],worst:sample(9,.27)};
  assert.ok(receptionReserve(ref,path,view,view,w)>.13);
  assert.equal(receptionReserve(path,ref,view,view,w),0);
  assert.equal(receptionReserve(ref,path,view,{poses:[{...view.poses[0],clear:false},view.poses[1]]},w),0);
});

test('unseen remote fire is retained as an expanding position envelope, never a free reload',()=>{
  const clock={d:9,until:15,flight:6,ammo:4238328784,power:1};
  const base={id:'N',kind:'Battleship',active:true,visible:true,h:180,speed:0,x:0,n:9,profile:{range:22,maxSpeed:45},exchangeClock:clock};
  const remote={...base,visible:false,id:'X',x:25,n:0,exchangeClock:null,lastSeenAge:2,uncertainty:.38};
  const obs={combatProfile:{solver:'secondary_surface',role:'secondary_cruiser'},own:{x:0,n:0},enemies:[base,remote],
    incomingForecast:()=>true,incomingAtImpact:()=>true,salvoReview:{lag:.18}};
  assert.equal(prepareExchange(obs,hull,16).remote.length,0); // beyond the short reach bound
  assert.equal(prepareExchange(obs,hull,45),null);
  const plan=prepareExchange(obs,hull,45,false,true);
  assert.equal(plan.sources.length,1);assert.equal(plan.remote[0].e,remote);
  const states=Array.from({length:33},(_,j)=>({x:0,n:.04*j,h:j===19?90:0,speed:33}));
  const v={states,steps:states.map(()=>[4,0]),poses:states.map(p=>[p.x,p.n,p.h]),gap:1,minShip:8,
    closing:true,away:0,end:states.at(-1)};
  const result=()=>turnPass(plan,v,{motion:{turning_radius_km:.8,propulsion:{max_forward:36}}},{step:p=>p},{trackingKm:.08});
  assert.ok(result().reloadSamples);
  remote.x=20;assert.equal(result(),null);
  assert.equal(prepareExchange(obs,hull,16),null);
  remote.x=25;remote.uncertainty=.01;assert.equal(prepareExchange(obs,hull,45,false,true),null);
  remote.uncertainty=.38;remote.lastSeenAge=NaN;
  assert.equal(prepareExchange(obs,hull,45,false,true),null);
});

test('partial fire only protects the particular bearing the remaining guns cannot reach',()=>{
  const e={id:'C',x:0,n:0,parameterId:4182718192,h:180,profile:{maxTurn:3,maxSpeed:45},
    fireCycle:{guardIn:9.63,batteryIn:10,mounts:4,allFired:false}};
  const c={d:13.1,flight:6.58,mounts:4,until:0};
  const row={id:'C',masked:[0,1],fired:[{index:2},{index:3}],total:4,observed:2};
  const plan={obs:{salvoReview:{sources:[row]}},hull};
  const possible=(p,t)=>maskedAtRelease(plan,e,c,p,t,13.1);
  assert.equal(possible({x:0,n:13.1},6),true);
  assert.equal(possible({x:13.1,n:0},6),false);
  assert.equal(possible({x:0,n:13.1},15),false);
  row.masked.pop();assert.equal(possible({x:0,n:13.1},6),false);
  assert.equal(c.until,0);
});

test('intersecting fire needs one feasible power and helm sequence within the checked water',()=>{
  const plan={hull,obs:{salvoReview:{lag:.1}}};
  const states=Array.from({length:17},(_,k)=>({x:0,n:k*.03,h:0,speed:25}));
  const v={states,steps:states.map(()=>[2,0]),gap:.40,minShip:6};
  const router={trackingKm:.08,field:{capsule:a=>a.map(()=>.28)}};
  const motion={step:(p,g,h)=>({...p,x:p.x+h*.005,n:p.n+.01*g})};
  const left={respond:2,need:.04,metric:p=>-p.x},right={respond:3,need:.04,metric:p=>p.x};
  const run=(...checks)=>jointReserve(plan,v,checks,16,motion,router);
  assert.ok(run(left)>=.04&&run(right)>=.04);
  assert.equal(run(left,right),0);
  assert.ok(run(left,{...left,respond:4})>=.04);
  router.field.capsule=a=>a.map((p,i)=>i===2?0:.28);assert.equal(run(left),0);
  router.field.capsule=()=>[];assert.equal(run(right),0);
  assert.deepEqual(v.steps[6],[2,0]);
});
