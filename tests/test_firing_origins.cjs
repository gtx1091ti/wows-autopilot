'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
const {FiringLineReview}=require('../wows_autopilot/firing_position');
const fleet=require('../wows_autopilot/fleet_weapons');
const subject=3539908432,ammo=4149199696;
const model=fleet.ownModel({mounts:[]},null,subject,ammo);
const real=loadBallisticLine('19_OC_PREY',undefined,null,ammo,subject);
const line=createLineOfFire(null,[],real);
const positions=[
  // Recorded planning origin and HE endpoint. Pose from the same observation.
  [-6.48085518,-1.08248421,148.55267,22.2133,1.44351996,-2.34676302,25.5],
  [-6.47168340,-1.05694824,138.78854,28.446,1.59640112,-2.28192572,8.5],
  [-6.41756837,-1.07072425,141.29108,14.6083,1.55333604,-2.17223938,1.5]
];
function run(values,flags={},geometry=line){
 const [x,n,h,speed,tx,tn,wait]=values,own={x,n,h,speed};
 const e={x:tx,n:tn,h:175,id:'other',active:true,visible:true,kind:'Cruiser',profile:{binding:{deckHeightM:6}}};
 const weapon={combatProfile:model.combatProfile,mainAmmo:'HE',mainMounts:model.mounts,
  bank:[{yaw:-43,available:true,readyAt:0},{yaw:-43,available:true,readyAt:0},{yaw:135,available:false,readyAt:24}],...flags};
 const review=new FiringLineReview();
 review.update(0,own,[e],geometry,20,null,()=>({wait,origin:own}),weapon);
 return review.current.get(e.id);
}
test('PREY: a ridge across the reference ray must not erase two viable forward mounts',()=>{
 for(const values of positions){
  const q=run(values);
  assert.ok(q.clearanceM<0);
  assert.equal(q.blocked,false);
  assert.deepEqual(q.mountWindow.clear,[0,256]);
  assert.equal(q.mountWindow.weaponReleaseAuthorized,false);
 }
});
test('an unbound ship, unavailable, untrained or reloading guns do not unmask a ridge',()=>{
 const point=positions[2];
 for(const flags of [{combatProfile:fleet.combatProfile(3760109296)},
  {bank:model.mounts.map(()=>({available:false,yaw:-43,readyAt:0}))},
  {bank:model.mounts.map(()=>({available:true,yaw:0,readyAt:0}))},
  {bank:model.mounts.map(()=>({available:true,yaw:-43,readyAt:30}))}]){
  assert.ok(run(point,flags).blocked);
 }
 assert.ok(run(point,{}, {...line,mountArc:null}).blocked);
 assert.ok(run(point,{}, {...line,mountArc:()=>null}).blocked);
});
test('a solid ridge across all forward guns remains blocked',()=>{
 const q=run([-6.23051661,-1.25302804,133.23,8.6,1.09268,-1.2404,9.5]);
 assert.equal(q.blocked,true);
});

const {opensOnReload}=require('../wows_autopilot/firing_position');
const {rankTargets}=require('../wows_autopilot/target_priority');
const near={active:true,visible:true,incomingReviewed:true,incomingBlocked:true,kind:'Battleship',
  parameterId:123,id:'near',profile:{main:1,range:18},x:4.6,n:0,h:90,speed:19,hpAbsolute:64000};
const own={x:0,n:0,h:90,speed:25};
const edge={readySeconds:4,projected:true,blocked:false,window:{clearSides:1}};
const estimate={positionAt:t=>({x:4.6-.05*t,n:0})};
test('a reciprocal lane can open while reloading without changing current exposure',()=>{
  const rays=[];
  const check=(from,start,course)=>{
    rays.push([from.x,start.x,course(1).x]);
    return {clear:from.x<4.39};
  };
  assert.equal(opensOnReload(edge,near,own,estimate,check,false),true);
  assert.equal(rays.length,3);
  assert.ok(rays.every(([x,p,q])=>x<4.6&&q>p));
  const far={...near,x:12.5,id:'far',hpAbsolute:61000,incomingBlocked:false};
  const rank=windows=>rankTargets(own,[far,near],{mainRangeKm:18,mainAmmo:'HE',firingWindow:windows});
  const rows=rank(new Map([['near',{...edge,opensOnReload:true}]]));
  assert.equal(rank()[0].id,'far');
  assert.equal(rows[0].id,'near');
  assert.equal(rows[0].threat,0);
  assert.equal(near.incomingBlocked,true);
  assert.equal(rank()[0].id,'far');
  assert.equal(edge.opensOnReload,undefined);
});
test('fleeting, unknown, unseen, fully discharged or unreachable return lines cannot take focus',()=>{
  const clear=()=>({clear:true});
  for(const delta of [{blocked:true},{projected:false},{courseUncertain:true},{readySeconds:null},
      {readySeconds:17},{requiredCourse:{}},{window:{clearSides:0}}])
    assert.equal(opensOnReload({...edge,...delta},near,own,estimate,clear,false),false);
  for(const delta of [{active:false},{visible:false},{incomingReviewed:false},{incomingBlocked:false},
      {fireCycle:{allFired:true,guardIn:9}},{profile:{range:1}},{profile:{range:15,binding:{mainBatteryAvailable:false}}}])
    assert.equal(opensOnReload(edge,{...near,...delta},own,estimate,clear,true),false);
  assert.equal(opensOnReload(edge,near,own,null,clear,true),false);
  assert.equal(opensOnReload(edge,near,own,estimate,()=>null,true),false);
  assert.equal(opensOnReload(edge,near,own,estimate,p=>({clear:p.x<4.34}),true),false);
  assert.equal(opensOnReload(edge,near,own,estimate,p=>({clear:p.x>4.34}),true),false);
  const partial={...edge,window:null,courseUncertain:true,mountWindow:{clear:[0,256]}};
  assert.equal(opensOnReload(partial,near,own,estimate,clear,false),false);
  assert.equal(opensOnReload(partial,near,own,estimate,clear,true),true);
});
