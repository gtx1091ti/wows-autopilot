'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {ContactSearch}=require('../wows_autopilot/contact_search');
const {EngagementLine}=require('../wows_autopilot/engagement_line');
const sea={width:42,height:42,at:()=>1};
function ship(patch={}){
  return {id:'A',parameterId:123,x:0,n:0,h:0,active:true,visible:false,kind:'Battleship',seenAt:100,
    profile:{maxTurn:3,maxSpeed:45,baseSpeedKnots:29},
    motionEstimate:{speedIsMeasured:true,northKmPerSecond:.065,eastKmPerSecond:0,turnRateDegS:0},
    ...patch};
}
const hidden=(s,age)=>({...s,lastSeenAge:age,uncertainty:.05+45*.0026854*age});
function packet(s,t,own={x:12,n:-8}){
  return {battleId:'one',now:100+t,enemies:[hidden(s,t)],own,allies:[]};
}
test('an opening contact turns gradually to the nearest friendly hull, without fabricating a sighting',()=>{
  const search=new ContactSearch(),e=ship();
  const run=(t,allies=[])=>search.update({...packet(e,t),allies},sea).get('A');
  for(let i=1;i<=4;i++)assert.ok(Math.abs(run(i).x)<1e-9);
  for(let i=5;i<35;i++)run(i);
  const v=run(35);
  assert.ok(v.x>.25&&v.n<35*.065);
  assert.equal(v.weaponReleaseAuthorized,false);
  assert.equal(v.inferred,true);
  assert.equal(v.reason,'possible_intercept');
  assert.deepEqual(run(35),v);
  assert.equal(e.visible,false);
  assert.deepEqual([e.x,e.n],[0,0]);
  search.clear();
  let last;
  for(let i=1;i<=35;i++)last=run(i,[{x:-10,n:-7}]);
  assert.ok(last.x<-.25);
  for(const kind of ['Cruiser','Destroyer']){
    search.clear();
    for(let t=1;t<=35;t++)last=search.update(packet(ship({kind}),t,{x:2,n:13}),sea).get('A');
    assert.equal(last.reason,'last_motion');
    assert.equal(last.x,0);
  }
});
test('stop on the water side of a coast and discard old or unbound contact histories',()=>{
  const s=new ContactSearch(),v=ship();
  const island={...sea,at:(x,n)=>.4-n};
  let out;
  for(let t=1;t<=12;t++)out=s.update(packet(v,t),island).get('A');
  assert.ok(out.n>0&&out.n<.4);assert.equal(out.reason,'coast_limit');
  assert.equal(s.update(packet({...v,visible:true},13),sea).size,0);
  assert.equal(s.update(packet(v,14),sea).size,0);
  for(const extra of [{battleId:'changed'},{now:104},{now:99},{enemies:[hidden(ship({parameterId:4}),2)]}]){
    s.clear();assert.equal(s.update(packet(v,1),sea).size,1);
    assert.equal(s.update({...packet(v,2),...extra},sea).size,0);
  }
  for(const bad of [{active:false},{motionEstimate:{}},{kind:'AirCarrier'},{kind:'Submarine'},
      {seenAt:null},{profile:{maxSpeed:1,maxTurn:3}}]){
    s.clear();assert.equal(s.update(packet({...v,...bad},1),sea).size,0);
  }
});
test('Atlantic: a later capture can outlast a motion gap without inventing an enemy in the zone',()=>{
  const own={x:9,n:8,h:90,speed:35};
  const objectives=[{x:-10,n:-8,label:'A'},{x:0,n:0,label:'B'},{x:10,n:8,label:'C'}];
  const stream=()=>{
    const search=new ContactSearch(),target=ship({x:8,n:0});
    const line=new EngagementLine({spawn:own,teamOrigin:{x:0,n:15},objectives,enemyRoster:['gone','A']},{widthKm:42,heightKm:42});
    line.seen.add('A');
    return (t,owner,attacking=false,patch={})=>{
      const o={...packet(target,t,own),allies:[{x:8,n:1}],confirmedRemovedIds:['gone'],
        bank:[],mainRangeKm:20.1,secondaryRangeKm:12.5,combatProfile:{solver:'secondary_surface'},
        executionFeedback:{searchAreas:objectives.map((p,i)=>({...p,owner:i?'ally':owner,
          enemy:!i&&attacking,contested:false,radius:4}))},...patch};
      o.searchFixes=search.update(o,sea);o.searchAreas=search.areas;
      return line.review(o,new Set());
    };
  };
  const read=stream();
  assert.equal(read(221,'enemy').searchContact,'A');
  assert.equal(read(222,'enemy').searchContact,'A');
  read(223,'neutral',true);read(224,'neutral',true);
  read(225,'unknown');read(226,'enemy');
  const result=read(227,'enemy');
  assert.equal(result.searchEvidence.reason,'later_enemy_capture');
  assert.equal(result.searchEvidence.weaponReleaseAuthorized,false);
  assert.deepEqual(result.destination.point,{x:-10,n:-8});
  assert.deepEqual(result.fireCandidates,[]);
  assert.equal(result.destination.sourceTarget,null);
  assert.equal(read(230,'enemy').searchContact,null);
  assert.equal(read(231,'enemy',false,{allies:[]}).searchContact,'A');
  assert.equal(read(232,'ally').searchContact,'A');
  assert.equal(read(233,'enemy').searchContact,'A');
  const reset=stream();
  reset(221,'neutral',true);reset(222,'neutral',true);reset(223,'enemy');
  assert.equal(reset(224,'enemy',false,{battleId:'two'}).searchContact,'A');
});

test('a newly contested sector redirects only search, with no assigned target',()=>{
  const own={x:0,n:10,speed:30,h:180};
  const objectives=[{x:-10,n:0,label:'A'},{x:0,n:0,label:'B'},{x:10,n:0,label:'C'}];
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives,enemyRoster:['gone','A']},
    {widthKm:42,heightKm:42});
  const e=ship({n:-10}),s=new ContactSearch();
  line.seen.add('A');
  const read=(t,enemy)=>{const o={...packet(e,t,own),bank:[],mainRangeKm:18,secondaryRangeKm:12,
      combatProfile:{solver:'secondary_surface'},confirmedRemovedIds:['gone'],
      executionFeedback:{searchAreas:objectives.map((p,i)=>({...p,enemy:i===1&&enemy}))}};
    o.searchFixes=s.update(o,sea);o.searchAreas=s.areas;
    return line.review(o,new Set());};
  const at1=read(1,true);
  assert.equal(at1.searchContact,'A');assert.ok(at1.destination.point.n>-10);
  const zone=read(2,true);
  assert.equal(zone.searchEvidence.reason,'occupied_sector');
  assert.deepEqual(zone.destination.point,{x:0,n:0});
  assert.equal(zone.destination.sourceTarget,null);assert.equal(zone.searchContact,null);
  assert.deepEqual(zone.fireCandidates,[]);
  assert.equal(zone.searchEvidence.weaponReleaseAuthorized,false);
  assert.equal(read(3,false).searchContact,'A');
});
