'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {combatProfile}=require('../wows_autopilot/fleet_weapons.js');
const {coverAngle,coverCourses,mainQuality,SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
const {rankingBattery,rankTargets}=require('../wows_autopilot/target_priority.js');
const {reviewIncoming,threatWeight}=require('../wows_autopilot/incoming_fire.js');
const {loadBallisticLine}=require('../wows_autopilot/ballistic_line.js');
const {pressure}=require('../wows_autopilot/sustained_tactics.js');
const own={x:0,n:0,h:0,speed:35};
const bb=(id,x,n,h=180)=>({id,x,n,h,visible:true,active:true,kind:'Battleship',speed:25,
  hp:100,hpAbsolute:55000,profile:{main:1,range:20,brawl:.5,closeRange:7,binding:{kind:'Battleship',baseHealth:55000}}});
const obs={own,enemies:[bb('near',-2,11),bb('other',2,13)],mainAmmo:'HE',secondaryRangeKm:12.5,
  damageAssumptions:{mainReloadSeconds:17,nominalScale:{AP:1,HE:.9}}};
test('cruiser protection changes near angles, not approach range or throttle limits',()=>{
  const model=require('../output/board-planner-input.json').model;
  const planner=new SustainedPlanner(model);
  for(const id of [3760109296,3676223216,3539908432]){
    const near=bb('near',6,6),current={...obs,enemies:[near],engagementLine:{},combatProfile:combatProfile(id)};
    assert.equal(current.combatProfile.main_ammunition,'HE');
    assert.equal(coverAngle(current,8),30);
    assert.equal(coverAngle(current,12),32);
    assert.equal(coverAngle(current,14),34);
    assert.equal(coverAngle(current,18),38);
    assert.equal(coverAngle(current,18.1),40);
    assert.equal(planner.openWaterGearFloor(current),planner.openWaterGearFloor({...current,combatProfile:null}));
    assert.equal(coverCourses(current)[0].heading,15);
    const stern={...current,enemies:[bb('astern',6,-6)]};
    assert.equal(coverCourses(stern)[0].heading,345);
    assert.deepEqual(coverCourses({...current,commitment:{target:'other'}}),coverCourses(current));
    assert.deepEqual(coverCourses({...current,lineOfFire:{mainClear:()=>false}}),[]);
    const second={...current,enemies:[near,bb('other',-6,6)]};
    assert.deepEqual(coverCourses({...second,commitment:{target:'other'}}),
                     coverCourses({...second,commitment:{target:'near'}}));
  }
  for(const id of [4074714928,3319740208,4284429648]){
    const p=combatProfile(id);
    assert.equal(p.main_ammunition,'keep_selected');
    assert.equal(coverAngle({...obs,combatProfile:p},8),40);
  }
});
test('actual HE readiness changes cruiser damage estimates, preserving battleship priority',()=>{
  const ship=bb('facing',0,9);
  const he={...obs,combatProfile:combatProfile(3760109296)};
  const ap={...he,mainAmmo:'AP'};
  const heavy={...obs,combatProfile:combatProfile(4284429648)};
  assert.deepEqual(rankingBattery(heavy),{});
  assert.deepEqual(rankingBattery(ap),{});
  assert.ok(mainQuality(ship,own,he)>mainQuality(ship,own,ap));
  assert.equal(mainQuality(ship,own,heavy),mainQuality(ship,own));
  const options=rankingBattery(he);
  assert.equal(options.reloadSeconds,17);
  assert.equal(options.mainAmmo,'HE');
  const value=rankTargets(own,[ship],options)[0];
  assert.ok(value.timeToKillSeconds<rankTargets(own,[ship])[0].timeToKillSeconds);
});

test('Atlantic 255: fire from Amagi and Enigheten is open; the ridge blocks Hawke only',()=>{
  const current={x:-1.2906827463,n:2.608472868,h:143.420763,speed:22};
  const enemies=[
    {...bb('Enigheten',1.813522,-7.107341),parameterId:4276041008},
    {...bb('Amagi',-1.623204,-12.109655),parameterId:4281284304},
    {...bb('Hawke',15.287433,6.275769),parameterId:4076812240}
  ];
  const planner={motion:{step:s=>({...s,x:s.x+.0176,n:s.n-.0233})}};
  const input={...obs,own:current,enemies,applied:{gear:2,rudder:-1},combatProfile:combatProfile(3539908432)};
  const check=ammo=>reviewIncoming(input,loadBallisticLine('14_atlantic',undefined,null,ammo),planner);
  const result=check(4149199696);
  assert.equal(result.incomingReview.radiusKm,18);
  assert.deepEqual(result.incomingReview.checks.map(x=>x.clear),[true,true,false]);
  assert.deepEqual(check(4237279984).incomingReview,result.incomingReview);
  assert.ok(result.incomingReview.checks[2].clearanceM<0);
  assert.deepEqual(pressure(current,result.enemies).threats.map(r=>r.id),['Enigheten','Amagi']);
  assert.equal(pressure(current,[result.enemies[2]]).total,0);
  assert.ok(pressure(current,[result.enemies[1]]).total>0);
  // The blocked ship is retained for collisions and outgoing targeting.
  assert.equal(result.enemies.length,3);
  assert.equal(rankTargets(current,[result.enemies[2]],{mainRangeKm:20})[0].threat,0);
});

test('cruiser BB review covers all lanes through 18 km and does not infer safety from unknown weapons',()=>{
  for(const x of [-15,0,15]){
    const input={...obs,own:{...own,x},applied:{gear:4,rudder:0},combatProfile:combatProfile(3760109296),
      enemies:[bb('at18',x,18),bb('beyond',x,18.1),bb('cross',x+16,0)]};
    const r=reviewIncoming(input,null,{});
    assert.deepEqual(pressure(input.own,r.enemies).threats.map(t=>t.id),['at18','cross']);
    assert.ok(threatWeight(10)>threatWeight(15)&&threatWeight(18)>0&&threatWeight(18.01)===0);
    const battleship={...input,combatProfile:combatProfile(4284429648)};
    assert.equal(reviewIncoming(battleship,null,{}),battleship);
  }
});

test('a blocked enemy keeps collision identity but releases the cruiser angle restriction',()=>{
  const e=bb('broadside',9,0);
  const inputs={...obs,own,enemies:[e],engagementLine:{},combatProfile:combatProfile(3760109296)};
  const first=reviewIncoming(inputs,{incoming:()=>({clear:false})},{});
  const next=reviewIncoming(inputs,{incoming:()=>({clear:true,flight:5})},{});
  assert.deepEqual(coverCourses(first),[]);
  assert.ok(coverCourses(next).length);
  assert.ok(first.enemies[0].active&&next.enemies[0].active);
  assert.ok(!('incomingBlocked' in e));
});
