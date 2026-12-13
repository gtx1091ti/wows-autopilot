const test=require('node:test'),assert=require('node:assert/strict');
const {waterTracks,possibleBeam}=require('../wows_autopilot/last_seen_battleships.js');
const field={width:42,height:42,at:()=>1},clear={mainClear:()=>true};
const own={x:0,n:0,h:0};
const ship={id:'A',kind:'Battleship',x:7,n:0,active:true,visible:false,lastSeenAge:6,
  motionEstimate:{speedIsMeasured:true,eastKmPerSecond:-.04,northKmPerSecond:0}};
test('only a measured, unobserved, live battleship generates water tracks',()=>{
  const obs={own,enemies:[ship]};
  const track=waterTracks(obs,field);
  assert.equal(track.length,1);
  assert.equal(possibleBeam(own,track,8,clear),true);
  assert.equal(possibleBeam({...own,h:90},track,8,clear),false);
  assert.equal(possibleBeam(own,track,8,{mainClear:()=>false}),false);
  assert.equal(possibleBeam(own,track,17,clear),false);
  for(const patch of [{visible:true},{active:false},{kind:'Destroyer'},{lastSeenAge:61},{motionEstimate:{speedIsMeasured:false}}])
    assert.deepEqual(waterTracks({own,enemies:[{...ship,...patch}]},field),[]);
});
test('tracks terminate at land instead of projecting the enemy through it',()=>{
  const coast={...field,at:x=>x-6.8};
  assert.deepEqual(waterTracks({own,enemies:[{...ship,lastSeenAge:12}]},coast),[]);
});
