const fs=require('node:fs'),assert=require('node:assert/strict');
const {create}=require('../wows_autopilot/board_planner.js');
const input=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8')),planner=create(input.model);
const scene=structuredClone(input.scene),result=planner.plan(scene);
assert.equal(result.best.target,'b');assert(result.best.supported);assert(result.canRecommendFire);
assert.equal(result.initial.find(e=>e.id==='a').barrels,4);assert.equal(result.initial.find(e=>e.id==='b').barrels,8);
assert(result.initial.find(e=>e.id==='a').enemyAngle>result.initial.find(e=>e.id==='b').enemyAngle);
assert(result.best.fullSeconds>=50);assert(result.best.peak<=30);assert.equal(result.best.crossfire,0);
assert(result.baseline.firstRisk<10);assert(result.baseline.peak>50);assert.equal(result.baseline.crossfire,0);
assert(result.best.rows.some(r=>r.h<40));
const urgent=structuredClone(scene);urgent.ships[1].urgent=true;
const emergency=planner.plan(urgent);assert.equal(emergency.best.target,'a');assert(emergency.canRecommendFire);
const empty=structuredClone(scene);empty.ships.slice(1).forEach(s=>s.active=false);
assert.equal(planner.plan(empty).canRecommendFire,false);
const cross=structuredClone(scene);
Object.assign(cross.ships[0],{x:12,n:10,h:0});Object.assign(cross.ships[1],{x:12,n:20,speed:0});
Object.assign(cross.ships[3],{x:22,n:10,speed:0});cross.ships[2].active=false;
const noSafe=planner.plan(cross);assert.equal(noSafe.canRecommendFire,false);assert(noSafe.best.crossfire>0);
const samples=[];
for(const [gear,rudder] of [[3,0],[4,2],[2,-1],[-1,0]]){
  let s=planner.initial(scene.ships[0]);const start=structuredClone(s);
  for(let i=0;i<80;i++)s=planner.step(s,gear,rudder,.25);
  samples.push({start,gear,rudder,duration:20,final:s});
}
fs.writeFileSync('output/board-motion-parity.json',JSON.stringify(samples,null,2));
fs.writeFileSync('output/board-planner-result.json',JSON.stringify(result,null,2));
console.log(JSON.stringify({current_scene_target:result.best.target,candidates:result.candidateCount,
 recommended_peak:result.best.peak,baseline_peak:result.baseline.peak,baseline_first_exposure_s:result.baseline.firstRisk,
 full_battery_access_s:result.best.fullSeconds,emergency_override:true,no_enemy_no_fire:true,crossfire_rejected:true,game_inputs:0}));
