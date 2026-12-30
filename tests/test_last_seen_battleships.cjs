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
test('Faroe: two recently lost batteries can keep a dual beam without a visible anchor',()=>{
  const b={...ship,id:'B',x:8,n:.4,parameterId:13};
  const tracks=waterTracks({own,enemies:[ship,b]},field);
  assert.equal(possibleBeam(own,tracks,4,clear,2),true);
  assert.equal(possibleBeam(own,[tracks[0],tracks[0]],4,clear,2),false);
  assert.equal(possibleBeam({...own,h:90},tracks,4,clear,2),false);
  assert.equal(possibleBeam(own,tracks,4,{incoming:p=>({clear:p.parameterId===13})},2),false);
  const reloading=waterTracks({own,enemies:[ship,b],
    salvoReview:{unseenBatteries:[{id:'B',parameterId:13,until:7}]}},field);
  assert.equal(possibleBeam(own,reloading,4,clear,2),false);
  assert.equal(possibleBeam(own,reloading,4,clear),true);
  assert.equal(possibleBeam(own,reloading,8,clear,2),true);
});
