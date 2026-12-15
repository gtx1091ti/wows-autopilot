// Regression for a last contact outside the opening line. No game input.
'use strict';
const assert=require('node:assert/strict');
const {test}=require('node:test');
const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
const {DirectorFoundation}=require('../tools/director_training_worker.cjs');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=require('../output/board-planner-input.json');
const catalog=loadSurfaceShipCatalog();
const map={frame:'centered_east_north_km',calibrationId:'synthetic',widthKm:42,heightKm:42};
const layout={spawn:{x:0,n:16},teamOrigin:{x:0,n:16},objectives:[
  {label:'A',x:-7.5,n:7},{label:'B',x:0,n:1},{label:'C',x:7.5,n:-6.5}]};
const own=create(model).initial({x:4.3,n:-9.1,h:335,speed:32});
function contact(id,parameterId,x,n,time){
  const f=catalog.ships[parameterId];
  return {id,parameterId,x,n,h:140,speed:20,yaw:0,healthFraction:.8,observedAt:time,
    policy:{source:'offline',version:1,effectiveRangeKm:Math.max(1,...[...f.batteries.artillery,...f.batteries.atba].map(b=>b.base_range_km||0)),
      advantageRangeKm:7,closePressure:.5,speedUpperKnots:Math.max(1,f.base_speed_knots)*1.2,
      turnRateUpperDegS:3,accelerationUpperKnotsS:1,torpedoThreatBoundDeclared:true}};
}
function transition(ownParameterId,range,unseen){
  const adapter=new DirectorFoundation(model,catalog);
  const removed=Array.from({length:unseen?9:10},(_,i)=>String(i));
  const packet={schema:1,build:catalog.build,ownParameterId,units:'km_degrees_knots_game_seconds',battleId:'offline',
    sequence:1,gameClock:100,map,own,healthFraction:.8,mainRangeKm:19.8,secondaryRangeKm:11.95,
    bank:seedBank(model,40,100),bankObservedAt:100,applied:{gear:own.gear,rudder:0},
    visibleEnemies:[contact('old',4276041424,0,-6,100)],confirmedRemovedIds:removed,commitment:null,
    mountBindingVerified:true,navigationClearanceKnown:true,modelScopeValidated:true,
    lineLayout:{...layout,enemyRoster:['cv','old',...removed,...(unseen?['unseen']:[])]},
    publicMap:{...map,mapName:'test',source:'synthetic fixture',obstacles:[],searchWaypoints:[{x:0,n:5}]}};
  const first=adapter.prepare(packet,100);
  assert.equal(first.execution.fireTarget,'old');
  assert.deepEqual(first.strategy.engagementLine.localIds,[]);
  return adapter.prepare({...packet,sequence:2,gameClock:101,bankObservedAt:101,
    visibleEnemies:[contact('cv',4181702096,own.x-.86*range,own.n-.51*range,101)],
    confirmedRemovedIds:[...removed,'old'],commitment:{...first.tactical,battleId:'offline'}},101);
}
for(const id of [4074714928,3319740208]){
  test('cross-line shot does not redirect transit '+id,()=>{
    const r=transition(id,15.6,true),l=r.strategy.engagementLine;
    assert.equal(r.execution.fireTarget,'cv');
    assert.equal(l.account.notConfirmedSunk,2);
    assert.equal(l.courseSubject,null);
    assert.equal(l.fireWhileTransiting,true);
    assert.equal(l.destination.sourceTarget,null);
    assert.equal(r.tactical.mode,'heading');
    assert.equal(l.label,'A');
  });
  test('confirmed removal outside our lane leaves a located survivor '+id,()=>{
    for(const d of [15.6,19,22.8]){
      const r=transition(id,d,false),l=r.strategy.engagementLine;
      assert.equal(l.account.notConfirmedSunk,1);
      assert.equal(l.destination.sourceTarget,'cv');
      assert.equal(r.execution.fireTarget,d<19.8?'cv':null);
    }
  });
}
test('unknown roster and zero threat do not hide a clear cross-line contact of any class',()=>{
  for(const kind of ['AirCarrier','Cruiser','Battleship','Destroyer']){
    const line=new EngagementLine(layout,map);
    const e={id:'other',x:-9,n:-17,h:120,speed:15,visible:true,active:true,kind,hpAbsolute:45000,hp:80,
      profile:{range:6,main:0,brawl:.5,closeRange:5,binding:{kind,baseHealth:50000}}};
    const obs={enemies:[e],own,now:100,mainRangeKm:19.8,secondaryRangeKm:11.95,bank:[]};
    const review=changes=>line.review({...obs,...changes},new Set());
    assert.deepEqual(review({}).fireCandidates,['other']);
    const blocked=review({now:101,blockedFireIds:new Set(['other'])});
    assert.deepEqual(blocked.fireCandidates,[]);
    assert.equal(blocked.blockedApproach,null);
    assert.deepEqual(review({now:102,enemies:[{...e,visible:false}]}).fireCandidates,[]);
  }
});
