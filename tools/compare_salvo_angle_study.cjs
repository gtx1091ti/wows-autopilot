'use strict';
const fs=require('node:fs'),{run,scenarios}=require('./rehearse_spawn_engagements.cjs');
const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
const results=[];
for(const scene of scenarios().filter(s=>['chase-left-36','risk-center-36','sequence-right-48','dd-with-opposite-bb-32'].includes(s.id))){
  for(const draft of [false,true]){
    globalThis.__SIM_SALVO_ANGLE_STUDY=draft;
    const result=run(scene,{plannerFactory:model=>new SustainedPlanner(model)});
    const rows=result.rows.filter(r=>r.combo.mode==='track');
    results.push({scene:scene.id,draft,shots:result.summary.shots,removed:result.summary.removed,
      narrow_posture_steps:rows.filter(r=>[20,28].includes(r.combo.angle)).length,
      minimum_visible_distance_km:result.summary.minVisibleDistance,stop:result.summary.terminated,
      game_inputs:result.summary.gameInputs});
  }
}
delete globalThis.__SIM_SALVO_ANGLE_STUDY;
fs.writeFileSync('output/wp-reports/salvo-angle-ab-20261210.json',JSON.stringify(results,null,2));
console.log(JSON.stringify(results.map(r=>[r.scene,r.draft,r.shots,r.narrow_posture_steps])));
