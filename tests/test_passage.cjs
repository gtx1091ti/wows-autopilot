'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const {TerrainField}=require('../wows_autopilot/terrain_field');
const {FieldRouter}=require('../wows_autopilot/field_router');
const {crossingRoute,passageGuide,choosePassage}=require('../wows_autopilot/passage');
const {turningPath,firingPosition}=require('../wows_autopilot/firing_position');
const packed=require('../output/wp-reports/WP14-packed-fields.json');
const m=require('../output/wp-reports/WP14-measured-margins.json');
const model={motion:{turning_radius_km:.87,rudder_rate_per_second:.231,propulsion:{max_forward:43.165}}};
const own={x:2.546385,n:-6.908811,h:16.083,speed:32.704};
const goal={x:5.38028,n:2.92039};
const field=new TerrainField(path.resolve(__dirname,'../output/map-distance-fields/packed'),
   packed['IDS_SPACES/38_CANADA'],{axis:.22398,beam:.03052});
const r=new FieldRouter(field,{margin:m.route_clearance_km,trackingKm:m.envelope_tracking_km,
  manoeuvreKm:m.manoeuvre_clearance_km,nearShoreSpeedRatio:m.near_shore_speed_ratio});

test('Canada: compare the actual outside passage and keep the original water graph',()=>{
  const before=r.route(own,goal),alt=crossingRoute(r,model,own,goal);
  assert.ok(alt);
  assert.ok(alt.short.culdesac);
  assert.ok(alt.short.length<alt.alternative.length);
  assert.ok(alt.short.score>alt.alternative.score);
  assert.deepEqual(alt.points.at(-1),goal);
  let last=own;
  for(const p of alt.points){
    assert.ok(r.segment(last,p));
    assert.ok(alt.router.segment(last,p));
    last=p;
  }
  assert.equal(alt.router.field,r.field);
  assert.equal(r.margin,m.route_clearance_km);
  assert.deepEqual(r.route(own,goal),before);
  assert.equal(r.withClearance(r.manoeuvreKm),alt.router);
  assert.equal(crossingRoute(r,model,own,{x:own.x,n:own.n-.2}),null);
});
test('only a feasible route with a dynamical continuation can obtain a pilotage order',()=>{
  assert.ok(passageGuide(r,model,own,goal)?.headings.length);
  assert.equal(passageGuide(null,model,own,goal),null);
  assert.equal(passageGuide(r,model,own,{x:own.x+.1,n:own.n}),null);
  const unsafe={newTerrainCollision:1};
  assert.equal(choosePassage({},r,{own},[],unsafe,{}),null);
  assert.equal(choosePassage({},r,{own},[],{torpedoRisk:1},{}),null);
});
test('a 1 km position astern can take longer than 2 km ahead',()=>{
  const s={x:0,n:0,h:0,speed:30};
  const ahead=turningPath(s,{x:0,n:2},.87),aft=turningPath(s,{x:0,n:-1},.87);
  assert.ok(Math.abs(ahead.km-2)<1e-5);
  assert.ok(aft.km>4);
  assert.ok(Math.abs(aft.turn)>180);
  const a=turningPath(s,{x:2,n:1},.87),b=turningPath(s,{x:-2,n:1},.87);
  assert.ok(Math.abs(a.km-b.km)<1e-5&&Math.abs(a.turn+b.turn)<1e-5);
  const router={segment:()=>true,route:()=>({reachable:false})};
  const line={mainClear:p=>p.n<=-.99||p.n>=1.95,secondaryClear:()=>true};
  const target={x:8,n:0,id:'A'};
  const selected=firingPosition(s,target,router,line,12,{model});
  assert.ok(selected.point.n>1.95);
  assert.equal(selected.projectedClear,true);
  line.mainClear=()=>false;
  assert.equal(firingPosition(s,target,router,line,12,{model,previous:{...selected,target:'A'}}),null);
});
test('a headland with no direct firing position still admits the checked bend',()=>{
  const s={x:0,n:0,h:90,speed:27},t={x:7,n:5,id:'A'};
  const line={mainClear:q=>q.n>=1.8,secondaryClear:()=>true};
  const router={segment:(a,b)=>a.x>0||b.n===0,
    route:()=>({reachable:true,points:[{x:1,n:0},{x:1,n:4},t]})};
  const result=firingPosition(s,t,router,line,12,{model});
  assert.equal(result.path,'water_route');
  assert.ok(result.point.n>=1.8);
  router.segment=()=>false;
  assert.equal(firingPosition(s,t,router,line,12,{model}),null);
});
