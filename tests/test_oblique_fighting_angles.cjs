const test=require('node:test'),assert=require('node:assert/strict');
const {SustainedPlanner,canBear,seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=require('../output/board-planner-input.json');
test('a moving close cruiser engagement offers both full stern-quarter arcs',()=>{
  const target={id:'C',kind:'Cruiser',x:3,n:-5,active:true,visible:true};
  const planner=new SustainedPlanner(model);
  const angles=planner.fightingAngles({own:{x:0,n:0,h:0,speed:25},enemies:[target],applied:{gear:4}},target.id);
  assert(angles.includes(180-38));
  assert(!angles.includes(148));
  for(const side of [-1,1])assert(model.mounts.every(m=>canBear(m,side*(180-38))));
});
test('slow fighting has bow- and stern-oblique options without fictitious full salvo',()=>{
  const own={x:0,n:0,h:0,speed:3};const target={id:'B',x:5,n:4,active:true,visible:true};
  const p=new SustainedPlanner(model);
  const angles=p.fightingAngles({own,enemies:[target],applied:{gear:0}},'B');
  for(const a of [32,148]){
    assert(angles.includes(a));assert.equal(model.mounts.filter(m=>canBear(m,a)).reduce((sum,m)=>sum+m.barrels,0),4);
  }
  assert.equal(model.mounts.filter(m=>canBear(m,38)).reduce((sum,m)=>sum+m.barrels,0),8);
  const stern=p.fightingAngles({own:{...own,h:180,speed:30},enemies:[target],applied:{gear:4}},'B');
  assert(stern.includes(148));
});

test('flank output on a different recipient cannot justify an oblique posture against the principal',()=>{
  const planner=new SustainedPlanner(model,{secondaryAllocator:()=>({allocations:[{targetId:'other',fraction:.5}]})});
  const make=(id,x,n)=>({id,x,n,h:0,speed:0,yaw:0,kind:'Battleship',visible:true,active:true,hp:100,
    profile:{main:1,brawl:.5,range:24,closeRange:8,opportunity:1,binding:{kind:'Battleship',baseHealth:80000}}});
  const angle=32*Math.PI/180,enemies=[make('principal',8*Math.sin(angle),8*Math.cos(angle)),make('other',-8,0)];
  const obs={now:0,own:planner.motion.initial({x:0,n:0,h:0,speed:0}),enemies,bank:seedBank(model,32),
    applied:{gear:0,rudder:0},healthFraction:1,bounds:24,mainRangeKm:16};
  const result=planner.simulateOnce(obs,{mode:'track',target:'principal',angle:32,side:1,gear:0},[enemies,enemies]);
  assert(result.secondaryRawSeconds>0);
  assert.equal(result.targetSecondarySeconds,0);
  assert.equal(result.firstTargetSecondary,null);
  assert.equal(result.firstPosture,0);
});

test('both flanks correct a projected 41 degree presentation at the outer boundary',()=>{
  const planner=new SustainedPlanner(model);
  planner.releaseSwing=(_own,_gear,_level,_wait,order)=>({turned:order,seconds:1,forward:0,right:0});
  const own={x:0,n:0,h:0,speed:25,yaw:0,rudder:0};
  for(const side of [-1,1])for(const [preset,actual,correction] of [[40,41,1],[140,139,-1]]){
    const a=side*actual*Math.PI/180;
    const target={id:'B',active:true,visible:true,x:8*Math.sin(a),n:8*Math.cos(a)};
    const combo={mode:'track',target:'B',side,angle:preset,gear:4};
    assert.equal(planner.command(own,[target],combo,0,{rudder:0}).rudder,side*correction);
  }
});
