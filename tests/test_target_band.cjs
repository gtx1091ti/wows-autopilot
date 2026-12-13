// User doctrine 12-09 and live battle 9 (381 s): with cruisers at 8.1-8.3 km the lock moved to a damaged cruiser
// at 13.9 km; in transit a battleship at 19.7 km took the lock. Nearest band first, finish and 2x value excepted.
'use strict';
const assert=require('assert');
const {rankTargets,chooseFocus}=require('../wows_autopilot/target_priority.js');
const own={x:0,n:0,h:0,speed:20,yaw:0};
const profile={range:16,main:1,maxSpeed:32};
const E=(id,kind,x,n,hp,maxHealth=45000)=>({id,kind,x,n,h:90,speed:20,yaw:0,active:true,visible:true,
  healthFraction:hp,hpAbsolute:hp*maxHealth,maxHealth,profile});
function rank(list){return rankTargets(own,list,{mainRangeKm:19.8});}
// 1. Damaged far cruiser does not outrank near cruisers.
let r=rank([E('ug','Cruiser',13.9,0,.3),E('c1','Cruiser',8.18,0,.62),E('c2','Cruiser',0,8.08,.95),E('bb','Battleship',-10.2,0,1,76000)]);
assert.notStrictEqual(r[0].id,'ug',JSON.stringify(r.map(x=>[x.id,x.tier,x.value])));
assert.strictEqual(r.find(x=>x.id==='ug').tier,1);
assert.strictEqual(chooseFocus(r,'ug',100,90).switch,true);
assert.strictEqual(chooseFocus(r,'ug',100,90).reason,'focus_outside_nearest_band');
// 2. A one-salvo finish outside the band stays eligible (fastest kill).
r=rank([E('fin','Cruiser',15.8,0,.01),E('bb','Battleship',5,0,1,76000)]);
assert.strictEqual(r.find(x=>x.id==='fin').tier,0);
// 3. Nothing shootable: nearest first, never the far battleship.
r=rank([E('ve','Battleship',0,-25,1,76000),E('cr','Cruiser',21,0,1)]);
assert.strictEqual(r[0].id,'cr');
// 4. Hysteresis at the band edge: a held target 0.6 km past the edge is kept.
r=rank([E('a','Cruiser',8,0,1),E('b','Cruiser',11.1,0,.5)]);
const b=r.find(x=>x.id==='b');assert.strictEqual(b.tier,1);
assert.notStrictEqual(chooseFocus(r,'b',100,90).reason,'focus_outside_nearest_band');
console.log('target band ok');

// Live battle 12: two blocked battleships at nearly equal range must not alternate.
{
  const {chooseFocus}=require('../wows_autopilot/target_priority.js');
  const a={id:'A',shootable:false,rangeKm:5.04,tier:2,value:.5,threat:1,salvosToKill:9};
  const b={id:'B',shootable:false,rangeKm:5.0,tier:2,value:14,threat:1,salvosToKill:1};
  const keep=chooseFocus([b,a],'A',100,0);
  if(keep.focus!=='A'||keep.reason!=='unshootable_keep_current')throw new Error('blocked near-equal range must keep current: '+JSON.stringify(keep));
  const far={...a,rangeKm:6.5};
  const sw=chooseFocus([b,far],'A',100,0);
  if(sw.focus!=='B')throw new Error('clearly nearer blocked ship may take over');
  console.log('unshootable hold ok');
}
