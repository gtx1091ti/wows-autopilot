/* Offline pose cases from the recorded Desert Tears battle. No game input. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {SustainedPlanner,seedBank,bearing,signed}=require('../wows_autopilot/sustained_tactics.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {bindProfile}=require('../wows_autopilot/decision_foundation.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json'));
const catalog=JSON.parse(fs.readFileSync('output/live-expanded-ship-catalog.json'));
const cases=JSON.parse(fs.readFileSync('output/current-joint-posture-cases.json')),report=[];
for(const row of cases.rows){
  const own=create(model).initial({...row.own,speed:row.speed,gear:row.gear});
  const enemies=row.enemies.map(e=>({...e,active:true,visible:true,profile:bindProfile(catalog,e.parameterId,e.policy)}));
  const target=row.frame<300?'41000':'40997',side=-1;
  const initialRelative=signed(bearing(own,enemies.find(e=>e.id===target))-own.h);
  const obs={now:row.now,own,enemies,bank:seedBank(model,initialRelative,row.now),applied:{gear:row.gear,rudder:row.rudder},
    commitment:{target,side,mode:'heading',heading:row.own.h,gear:row.gear},healthFraction:row.own.hpAbsolute/76100,
    mainRangeKm:19.8,secondaryRangeKm:12.5,mainAmmo:'AP',mapBounds:{xmin:-21,xmax:21,nmin:-21,nmax:21},
    obstacles:cases.map.obstacles,bounds:21,engagementLine:{phase:'battle',goal:'engage_current_line',task:'engage_current_line',label:'A',
      engagementSubject:target,fireCandidates:enemies.map(e=>e.id),localIds:enemies.map(e=>e.id),progress:{stalled:false,recovery:null},account:{}}};
  const planner=new SustainedPlanner(model),result=planner.decide(obs),subject=enemies.find(e=>e.id===target);
  const heading=result.combo.mode==='track'?bearing(own,subject)-result.combo.side*result.combo.angle:result.combo.heading;
  report.push({frame:row.frame,combo:result.combo,reason:result.reason,planning:result.strategy.planningWindows,
    desiredHeading:heading,aspectAtCurrentPositions:enemies.map(e=>({id:e.id,relative:signed(bearing(own,e)-heading)})),top:result.top});
}
const outcome={scope:'Observed ship positions, headings and speed differences; initialized ready turret banks and zero initial rudder/yaw. No claim of realized route or gun alignment.',cases:report,gameInputs:0};
fs.writeFileSync('output/joint-posture-choice-review.json',JSON.stringify(outcome,null,2));
for(const row of report)console.log(JSON.stringify({frame:row.frame,combo:row.combo,desiredHeading:row.desiredHeading,angles:row.aspectAtCurrentPositions}));
assert(report.find(r=>r.frame===235).combo.gear>0,'first contact must not force stop/reverse');
for(const frame of [940,980]){
  const result=report.find(r=>r.frame===frame);
  assert.equal(result.combo.target,'40997');assert.equal(result.combo.side,1);
  assert(result.combo.gear>0);
}
