'use strict';
// §36: one calibrated line-of-fire model (terrain field land length -> observed pClear) shared by every layer.
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.resolve(__dirname,'..');
const {createLineOfFire,probabilityForLand,CALIBRATION,MAIN_LINE_MIN_P}=require(path.join(root,'wows_autopilot/line_of_fire.js'));
const {loadSecondaryBundle,createSecondaryAllocation}=require(path.join(root,'tools/director_training_worker.cjs'));

// Synthetic signed field: an island strip across north between n0 and n1 (land where field<=0).
const strip=(n0,n1)=>({at:(x,n)=>n>=n0&&n<=n1?-.1:.5});

test('calibration is monotone non-increasing and starts near certainty',()=>{
  for(let i=1;i<CALIBRATION.length;i++)assert.ok(CALIBRATION[i][1]<=CALIBRATION[i-1][1]);
  assert.ok(probabilityForLand(0)>.99);assert.ok(probabilityForLand(10)>=.19);
  let last=1;for(let d=0;d<=8;d+=.05){const p=probabilityForLand(d);assert.ok(p<=last+1e-12);last=p;}
});

test('a low island the circles would block is still a likely main line (battle 16, 3437 s salvo hit)',()=>{
  const lof=createLineOfFire(strip(4,4.4),[{x:0,n:4.2,radiusKm:1.2}]);
  const m=lof.measure({x:0,n:0},{x:0,n:10});
  assert.equal(m.source,'terrain_field');
  assert.ok(Math.abs(m.landKm-.4)<=.06,String(m.landKm));
  assert.ok(m.pClear>.85);assert.ok(lof.mainClear({x:0,n:0},{x:0,n:10}));
  assert.equal(lof.secondaryClear({x:0,n:0},{x:0,n:10}),false);
});

test('a wide landmass is not credited as a main line',()=>{
  const lof=createLineOfFire(strip(3,6.5));
  const m=lof.measure({x:0,n:0},{x:0,n:10});
  assert.ok(m.pClear<MAIN_LINE_MIN_P);assert.equal(lof.mainClear({x:0,n:0},{x:0,n:10}),false);
});

test('shore under the shooter or the target is not counted as crossed land',()=>{
  const lof=createLineOfFire(strip(-.1,.2));
  const m=lof.measure({x:0,n:0},{x:0,n:8});
  assert.equal(m.landKm,0);assert.ok(lof.secondaryClear({x:0,n:0},{x:0,n:8}));
});

test('without a bound field the circle proxy is binary and unchanged',()=>{
  const lof=createLineOfFire(null,[{x:0,n:5,radiusKm:1}]);
  assert.equal(lof.measure({x:0,n:0},{x:0,n:10}).pClear,0);
  assert.equal(lof.measure({x:3,n:0},{x:3,n:10}).pClear,1);
});

test('secondary allocator uses the supplied calibrated line instead of the circles',()=>{
  const loaded=loadSecondaryBundle(),a=createSecondaryAllocation(loaded.bundle);a.reset({secondaryRangeKm:12.5});
  const own={x:0,n:0,h:90,teamId:1},enemy={id:'A',x:0,n:8,active:true,visible:true,teamId:2,hp:100};
  const circles=[{x:0,n:4,radiusKm:1}];
  assert.equal(a.allocation(own,[enemy],'A',circles).allocations.length,0);
  const lof=createLineOfFire(strip(10,11),circles);
  const result=a.allocation(own,[enemy],'A',circles,(p,q)=>lof.secondaryClear(p,q));
  assert.equal(result.occlusionSource,'calibrated_terrain_field_line');
  assert.ok(result.allocations.some(r=>r.targetId==='A'));
});
const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
test('strategic secondary access passes the bound firing line to its allocator',()=>{
  const own={x:0,n:0,h:0},enemy={id:'A',x:4,n:0};
  const allocator=(a,contacts,priority,obstacles,line)=>({allocations:line(a,contacts[0])?[{targetId:priority,fraction:.75}]:[]});
  const planner={model:{mounts:[]},secondaryAllocator:allocator,mainAccess:SustainedPlanner.prototype.mainAccess};
  for(const clear of [false,true]){
    const obs={own,bank:[],now:0,lineOfFire:{secondaryClear:()=>clear}};
    const access=SustainedPlanner.prototype.fireAccess.call(planner,obs,enemy);
    assert.equal(access.secondaryInArc,clear);
    assert.equal(access.secondaryAllocation,clear?.75:0);
  }
});
const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
test('engagement line selects the accessible opponent before posture planning',()=>{
  const own={x:0,n:-8,h:0,speed:20};
  const e=id=>({id,x:0,n:0,h:180,speed:15,visible:true,active:true,kind:'Battleship',hpAbsolute:40000,hp:80,
    profile:{range:20,main:1,brawl:.5,closeRange:6,binding:{kind:'Battleship',baseHealth:50000}}});
  const enemies=[e('A'),e('B')];
  for(const blocked of ['A','B']){
    const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[],enemyRoster:['A','B']},{widthKm:42,heightKm:42});
    const obs={enemies,own,now:5,mainRangeKm:18,secondaryRangeKm:12,bank:[],
      lineOfFire:{mainClear:(_own,enemy)=>enemy.id!==blocked}};
    const result=line.review(obs,new Set(),(_s,p)=>p);
    assert.equal(result.engagementSubject,blocked==='A'?'B':'A');
  }
});
