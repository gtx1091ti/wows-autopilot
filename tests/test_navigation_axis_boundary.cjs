'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
const {model}=require('../output/board-planner-input.json');

test('absolute heading remains valid near zero and 180 degrees on either side',()=>{
  const planner=new SustainedPlanner(model);
  for(const side of [1,-1]){
    for(const angle of [0,.1,.49,.51,179.49,179.51,180]){
      const obs={own:{x:0,n:0},now:1,bank:[],enemies:[{x:0,n:5,id:'T',active:true,visible:true}],
                 openingDeparture:{active:true}};
      const combo={target:'T',mode:'heading',heading:(360-side*angle)%360,side,gear:4};
      const result=planner.applyReloadHull(obs,{combo},[],{});
      if(angle<.5||angle>=179.5)assert.equal(result.audit.baseAngle,null);
      else assert.equal(result.audit.baseAngle,Math.round(angle));
      assert.deepEqual(result.chosen.combo,combo);
    }
  }
});
