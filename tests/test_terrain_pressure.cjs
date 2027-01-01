'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {pressure}=require('../wows_autopilot/sustained_tactics');
const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
const {reviewIncoming}=require('../wows_autopilot/incoming_fire');
const profile={main:1.0,range:20,closeRange:5,brawl:2,overmatchFloor:.1,binding:{kind:'Battleship',mainBatteryAvailable:true}};
const sample=(id,record)=>({
  own:{x:record[0],n:record[1],h:record[2],speed:record[3],courseSlip:record[4]},
  foe:{x:record[5],n:record[6],h:record[7],speed:record[8],active:true,visible:true,id:String(id),
    parameterId:id,kind:'Battleship',profile,futurePosition:true,incomingReviewed:true,incomingBlocked:false}
});
test('real map positions entering and leaving the island shadow give symmetric gun-pressure decisions',()=>{
  // The exposed positions of the last two cases were moved out of the shadow
  // (0.3 and 1.3 km). At the recorded ones real shells do not pass the crest.
  const cases=[
    ['54_FAROE',4076812080,[4.9287,-7.896,67.2968,33.915,-17.4714,16.28733,-4.11932,230.44922,11.71268],
      [5.5435,-7.3988,11.4331,19.4073,-2.7821,15.98339,-4.38835,226.93828,11.42998]],
    ['54_FAROE',4281284304,[-3.22,-.63,152.7139,34.8446,-1.8338,-6.51792,9.69679,170.5519,14.2274],
      [-2.7278,-1.1574,122.5798,25.6789,-3.0811,-6.37996,9.33013,146.80501,11.20352]],
    ['45_ZIGZAG',4181669872,[8.24,-1.51,278.004,35.0897,-17.812,-3.58845,-7.06737,144.45812,18.3458],
      [6.6193,-.4644,259.188,32.6186,13.9947,-3.02996,-7.52761,113.78025,0]]
  ];
  for(const [chart,id,a,b] of cases){
    const binding=loadBallisticLine('IDS_SPACES/'+chart);
    const incoming=reviewIncoming({own:{x:0,n:0},applied:{rudder:0},enemies:[]},binding,{}).incomingForecast;
    for(const wasScreened of [false,true]){
      const start=sample(id,a),hidden=sample(id,b);
      const assess=({own,foe})=>pressure(own,[{...foe,wasScreened}],null,incoming);
      assert.equal(assess(hidden).total,0);
      assert.ok(assess(start).total>0);
      assert.deepEqual(assess(start),pressure(start.own,[start.foe]));
      const extra={...start.foe,x:hidden.own.x+10,n:hidden.own.n,id:'B',incomingReviewed:false};
      assert.deepEqual(pressure(hidden.own,[extra,hidden.foe],null,incoming),pressure(hidden.own,[extra]));
    }
  }
});
test('screening guns does not cancel a neighbouring collision risk, uncertain fire or actual visibility evidence',()=>{
  const {own,foe}=sample(4281284304,[0,0,0,30,0,1,1,210,20]);
  const state={zone:2.5,bb:[],minTorp:Infinity,close:false,torpRisk:0};
  const post=pressure(own,[foe],state,()=>false);
  assert.ok(post.total>0);assert.ok(state.close);assert.deepEqual(state.bb,[]);
  assert.equal(post.threats[0].fireWeight,0);
  const far={...foe,x:10};
  assert.ok(pressure(own,[far],null,null).total>0);
  assert.ok(pressure(own,[{...far,visible:false}],null,()=>false).total>0);
  assert.ok(pressure(own,[{...far,futurePosition:false}],null,()=>false).total>0);
  assert.equal(pressure(own,[{...far,futurePosition:false,incomingBlocked:true}],null,()=>true).total,0);
});
