'use strict';
const assert=require('node:assert/strict');
const {torpedoAttackCandidates}=require('../wows_autopilot/battle_director.js');

// Synthetic game UI state. Vary the HUD distance independently of the map.
const field={width:10,height:10,alpha:{grid:{x0:-5,n0:5,dx:.1,dn:.1,width:100,height:100},
                                       mask:new Uint8Array(10000)}};
const own={x:0,n:0,h:0};
const target={id:'fixture',x:-2.4,n:0,h:0,speed:0,active:true,visible:true,kind:'Battleship',hpAbsolute:9999,
              motionEstimate:{speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:0}};
const review=(changes,running=[])=>torpedoAttackCandidates(own,[{...target,...changes}],field,
    [0],4251337520,{0:own},running);
for(const [distance,hp,allowed] of [
    [2.5,1,true],[2.499,9999,true],[2.5001,9999,false],[2.5001,10000,true],
    [.442,9837,true],[.304,0,false],[0,1,false],[null,1,false],[4.01,30000,false],
]){
    const result=review({observedRangeKm:distance,hpAbsolute:hp});
    assert.deepEqual(result.candidates,allowed?['fixture']:[],JSON.stringify({distance,hp}));
}
assert.deepEqual(review({x:-2.51,observedRangeKm:2.5}).candidates,['fixture']);
assert.deepEqual(review({x:-2.51}).candidates,[]);
assert.deepEqual(review({x:-2.5}).candidates,['fixture']);
assert.deepEqual(review({visible:false}).candidates,[]);
assert.deepEqual(review({active:false}).candidates,[]);
const pending=review({observedRangeKm:2.5},[{x:-2.4,n:0,vx:0,vn:0}]);
assert.deepEqual(pending.candidates,[]);
assert.equal(pending.reviewed[0].runningTorpedoes,1);
assert.equal(pending.salvoInFlight.length,1);
console.log('Game HP and distance policy checks passed');
