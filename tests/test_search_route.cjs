'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
const {TerrainField}=require('../wows_autopilot/terrain_field.js');
const {FieldRouter}=require('../wows_autopilot/field_router.js');
const {searchTurn}=require('../wows_autopilot/passage.js');
const {searchBatteryThreat}=require('../wows_autopilot/last_seen_battleships.js');
const fields=require('../output/wp-reports/WP14-packed-fields.json');
const m=require('../output/wp-reports/WP14-measured-margins.json');
const opts={margin:m.route_clearance_km,trackingKm:m.envelope_tracking_km,manoeuvreKm:m.manoeuvre_clearance_km,
  nearShoreSpeedRatio:m.near_shore_speed_ratio};
const water=name=>new FieldRouter(new TerrainField(require('node:path').join(__dirname,'../output/map-distance-fields/packed'),
  fields['IDS_SPACES/'+name]),opts);
const south=water('22_TIERRA_DEL_FUEGO'),okinawa=water('40_OKINAWA');
const fix={x:8.92409,n:.00605,id:'contact'},stale={x:13.14126,n:9.73896};
function create(router=south){
  const line=new EngagementLine({spawn:{x:10,n:14},teamOrigin:{x:0,n:14},objectives:[],enemyRoster:['contact']},
    {widthKm:48,heightKm:48});
  line.waterKm=(a,b)=>router.costToGo(a,b)?.km;
  return line;
}
test('Tierra del Fuego 600/634/652/653: progress follows the search, not an abandoned firing station',()=>{
  for(const id of ['contact','other']){
    const line=create(),goal={...fix,id};
    const sample=(now,own,search)=>line.reviewProgress({now,own,enemies:[],bank:[{reloadSeconds:27}],
      previousWaypoint:stale},null,goal,false,{},()=>assert.fail('moving on the search route'),search);
    sample(0,{x:15.14493,n:9.62695},false);
    const a={x:15.35258,n:8.55532},b={x:15.88507,n:8.21526};
    assert.ok(line.waterKm(b,stale)>line.waterKm(a,stale));
    assert.ok(line.waterKm(b,goal)<line.waterKm(a,goal)-.3);
    assert.equal(sample(17.4,a,true).progress.secondsWithoutProgress,17.4);
    assert.equal(sample(26.6,b,true).progress.secondsWithoutProgress,0);
    assert.equal(sample(27.09,{x:15.91701,n:8.21173},true).recovery,null);
  }
});
test('a missing water cost cannot shorten a search by measuring through an island',()=>{
  const line=create();
  const tick=(now,x)=>line.reviewProgress({own:{x,n:0},now,enemies:[]},null,fix,false,{},null,true);
  line.waterKm=()=>20;
  tick(0,0);
  line.waterKm=()=>null;
  assert.equal(tick(8,1).progress.secondsWithoutProgress,8);
  line.waterKm=()=>19.9;
  assert.equal(tick(12,1.5).progress.secondsWithoutProgress,12);
  line.waterKm=()=>19.5;
  assert.equal(tick(14,2).progress.secondsWithoutProgress,0);
});
test('a stalled search still reroutes, even if the contact changes while stationary',()=>{
  const line=create(),own={x:15.917,n:8.212,h:93};
  const via={x:17.0625,n:5.0625};
  const check=(now,id,search)=>line.reviewProgress({now,own,enemies:[],bank:[{reloadSeconds:27}]},
    null,{...fix,id},false,{},(a,b,c,d,searching)=>{assert.equal(searching,true);return via;},search);
  check(0,'a',true);check(18,'b',true);
  assert.equal(check(27.1,'c',true).recovery.point,via);
  const resumed=check(28,'c',false);
  assert.equal(resumed.recovery,null);
});
test('a direct run to the north cannot replace a shorter two-leg water route around the bank',()=>{
  const own={x:15.91701,n:8.21173,h:93.27},back={x:11.4375,n:16.3125},pass={x:17.0625,n:5.0625};
  assert.ok(south.segment(own,back));assert.ok(!south.segment(own,pass));
  for(const turn of [.58,.87,1.05]){
    assert.equal(south.searchDetour(own,fix,[back,pass],turn),pass);
    assert.equal(south.searchDetour(own,fix,[back],turn),null);
  }
});
test('Okinawa: allow a turn out of the bay while avoiding the second wrong-way leg',()=>{
  const own={x:-1.68335,n:3.84515,h:39.8},goal={x:-1.98935,n:-6.65851};
  const west={x:-7.38281,n:-.49219},far={x:1.47656,n:6.72656},mouth={x:1.14844,n:-1.47656};
  assert.equal(okinawa.searchDetour(own,goal,[west,mouth,far],.87),mouth);
  assert.equal(okinawa.searchDetour({x:-2.132,n:5.77,h:304},goal,[far],.87),null);
  assert.ok(okinawa.route(own,mouth).reachable&&okinawa.route(mouth,goal).reachable);
});
test('search turn progress requires displacement and a shorter continuation for the same fix',()=>{
  const line=create(),a={x:15.5,n:8.5,h:40},b={x:16,n:8.5,h:325};
  const step=(t,p,km,g=fix)=>line.observeSearchTurn(p,g,{reason:'search_turn_exit',remainingKm:km,lookaheadSeconds:48},t);
  line.reviewProgress({now:0,own:a,enemies:[]},null,fix,false,{},null,true);
  step(0,a,12);step(1,{...a,h:5},10);
  assert.equal(line.progress.since,0);
  step(6,b,12.5);assert.equal(line.progress.since,0);
  step(7,b,11.6);assert.equal(line.progress.since,7);
  step(12,a,8,stale);assert.equal(line.progress.since,7);
  step(13,b,8.5,stale);assert.equal(line.progress.since,7);
});
test('Okinawa: a stale fix remains searchable without imposing a fictitious gun bearing',()=>{
  const own={x:0,n:0,h:0};
  const stale={id:'BB',visible:false,lastSeenAge:205,uncertainty:21};
  assert.equal(searchBatteryThreat(stale,own,9.46,[],0,null),false);
  assert.equal(searchBatteryThreat({...stale,visible:true},own,9.46,[],0,null),true);
  assert.equal(searchBatteryThreat({...stale,lastSeenAge:5},own,9.46,[],0,null),true);
  assert.equal(searchBatteryThreat({...stale,uncertainty:3},own,9.46,[],0,null),true);
});
test('a lost battery stays dangerous if any feasible bearing is open or unknown',()=>{
  const own={x:0,n:0,h:0};
  const e={id:'B',parameterId:42,visible:false,x:10,n:0,lastSeenAge:4,uncertainty:.6};
  const fix={x:10,n:1},opening={x:10,n:2};
  const tracks=[{id:'B',poses:[[fix,fix],[fix,opening],[fix]]}];
  const check=(t,probe)=>searchBatteryThreat(e,own,10,tracks,t,{incoming:(q,end,forecast,fast)=>{
    assert.equal(q.parameterId,42);assert.equal(end,own);assert.equal(fast,true);return probe(q);
  }});
  const masked=q=>({clear:q.n===2});
  assert.equal(check(0,masked),false);
  assert.equal(check(.5,masked),true);
  assert.equal(check(0,q=>({clear:q.n===0})),true);
  assert.equal(check(0,q=>q.n===1?null:{clear:false}),true);
  assert.equal(check(1,masked),true);
  assert.equal(check(20,masked),true);
});
test('turn continuation checks both sides and preserves first-leg and second-leg safety',()=>{
  const own={x:0,n:0,h:0,speed:32,rudder:0},goal={x:0,n:-9};
  const obs={own,now:1,enemies:[],allies:[],torpedoes:[]};
  const candidate=(x,h)=>({terminalShip:{...own,x,h},combo:{mode:'heading',gear:4,heading:h},
    terminalControls:{gear:4,rudder:0},minClear:.8,terminalHeading:h,bbExposure:0,rangedExposure:0,peakCloseAngle:0});
  const left=candidate(-1,240),right=candidate(1,120);
  const planner={advance:s=>({...s,n:s.n-.035,h:180})};
  const router={trackingKm:.061,manoeuvreKm:.34,transitGuide:s=>({toward:goal,km:Math.hypot(s.x,s.n+9)}),
    field:{capsule:poses=>poses.map(([x,n])=>x<0&&n<-1?.03:.65)}};
  const model={motion:{turning_radius_km:.87,propulsion:{max_forward:42},rudder_rate_per_second:.23}};
  const choose=(o=obs,paths=[left,right])=>searchTurn(planner,router,o,paths,left,goal,model);
  assert.equal(choose().choice,right);
  assert.equal(choose(obs,[left,{...right,collision:1}]),null);
  assert.equal(choose(obs,[left,{...right,torpedoRisk:1}]),null);
  assert.equal(choose(obs,[left,{...right,maxDualRun:1}]),null);
  assert.equal(choose({...obs,enemies:[{x:2,n:-2,active:true,visible:true}]}),null);
  assert.equal(choose({...obs,own:{...own,h:180}}),null);
  assert.equal(choose({...obs,torpedoGuard:{blocking:true}}),null);
  assert.equal(choose({...obs,allies:[{x:1,n:-1.5,vx:0,vn:0,h:0}]}),null);
  const loss={...obs,now:10,executionFeedback:{mainShot:{target:'prior',at:7}},bank:[{reloadSeconds:27}],
    mainRangeKm:20,enemies:[{id:'prior',x:0,n:-12,visible:false,active:true,lastSeenAge:2}]};
  assert.equal(choose(loss),null);
  assert.equal(choose({...loss,now:40}).choice,right);
  assert.equal(choose({...loss,enemies:[]}).choice,right);
});
