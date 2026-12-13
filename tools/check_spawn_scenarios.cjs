const fs=require('node:fs'),assert=require('node:assert/strict');
const report=JSON.parse(fs.readFileSync('output/spawn-engagement-rehearsal.json','utf8'));
const byId=Object.fromEntries(report.results.map(c=>[c.scene.id,c]));let checks=0;
const check=(value,message)=>{assert(value,message);checks++;};
check(report.kind==='synthetic_spawn_to_contact_closed_loop'&&report.gameInputs===0,'explicit synthetic/no-input scope');
check(new Set(report.results.map(c=>c.scene.size)).size===3,'three distinct map scales');
for(const c of report.results){
  check(c.scene.own.speed===0&&c.scene.own.n===-c.scene.size*.36,'full spawn start '+c.scene.id);
  check(c.rows[0].phase==='transit','start in transit '+c.scene.id);
  check(c.summary.gameInputs===0&&c.summary.damageModelPresent,'no live input and declared damage '+c.scene.id);
  check(c.rows.every((r,i)=>i===0||r.t>c.rows[i-1].t),'ordered time '+c.scene.id);
  check(c.rows.every(r=>r.predicted.length===7&&r.predicted[0].t===r.assessmentAt&&r.predicted.at(-1).t-r.assessmentAt===60),'forecast clock '+c.scene.id);
  for(const removed of c.events.filter(e=>e.kind==='synthetic_removal')){
    check(c.rows.filter(r=>r.t>=removed.t).every(r=>r.combo.target!==removed.target),'removed contact cannot stay primary '+c.scene.id);
  }
  check(c.assumptions.some(s=>s.includes('not actual ship concealment')),'visibility gate disclosed '+c.scene.id);
}
const inbound=byId['dd-inbound-left-32'],away=byId['dd-away-left-32'],low=byId['dd-low-left-32'];
check(inbound.events.some(e=>e.kind==='decision'&&['contain_torpedo_approach','evade_torpedo_approach'].includes(e.mode)),'7km starts special threat response');
check(inbound.rows.some(r=>r.threatAssessments.some(a=>a.closeTorpedoThreat&&a.threatLevel==='extreme')),'7km approaching DD extreme');
check(away.events.some(e=>e.kind==='enemy_turn')&&away.summary.minVisibleDistance>inbound.summary.minVisibleDistance,'physical early turn changes encounter geometry');
check(low.summary.removed.includes('A')&&!inbound.summary.removed.includes('A'),'HP changes conditional synthetic outcome');
check(low.events.some(e=>e.kind==='decision'&&e.mode==='finish_manageable_approach'),'manageable low-health approach receives distinct strategy');
const sequence=byId['sequence-right-48'];
check(sequence.summary.removed.includes('A')&&sequence.summary.removed.includes('B'),'sequential targets removed under stated damage model');
check(sequence.rows.some(r=>r.phase==='transit'&&r.combo.target==='C'&&r.t>sequence.events.filter(e=>e.kind==='synthetic_removal').at(-1).t),'resume transit to distant battle');
check(byId['torp-ca-late-right-36'].rows.some(r=>r.threatAssessments.some(a=>a.kind==='Cruiser'&&a.closeTorpedoThreat)),'late-observed torpedo cruiser covered');
const approaching=byId['dd-paired-approach-32'],chased=byId['dd-paired-chased-32'];
if(approaching&&chased){
  const left=structuredClone(approaching.scene.enemies[0]),right=structuredClone(chased.scene.enemies[0]);delete left.h;delete right.h;
  check(JSON.stringify(left)===JSON.stringify(right)&&JSON.stringify(approaching.scene.own)===JSON.stringify(chased.scene.own),'paired heading is the only initial kinematic difference');
  check(chased.rows.some(r=>r.threatAssessments.some(a=>a.orientation==='withdrawing_but_being_pursued')),'back-facing pursuit is observed');
  check(chased.rows.some(r=>r.combo.gear===4&&r.phase==='combat'&&r.threatAssessments.some(a=>a.orientation==='withdrawing_but_being_pursued')),'7km pursuit may keep full telegraph');
}
const crossfire=byId['dd-with-opposite-bb-32'];
if(crossfire){
  check(crossfire.rows.some(r=>r.enemies.some(e=>e.id==='A'&&e.visible)&&r.enemies.some(e=>e.id==='B'&&e.visible)),'DD and opposite battleship jointly observed');
  check(crossfire.rows.filter(r=>r.engagementBasis).every(r=>r.engagementBasis.allKnownThreatsRetained&&
    r.engagementBasis.selectedGeometryCost<=r.engagementBasis.minimumGeometryCost+.120001),'geometry admissibility precedes requested-DD preference');
}
const snapshots=Object.fromEntries((report.snapshots||[]).map(c=>[c.scene.id,c]));
check(Object.keys(snapshots).length===4,'four explicit instantaneous posture comparisons');
check(snapshots['posture-pursuit'].rows[0].mode==='pursue_small_craft'&&snapshots['posture-pursuit'].rows[0].combo.gear===4,'stable same-course pursuit may remain at full telegraph');
check(snapshots['posture-kite'].rows[0].mode==='sustain_kiting_engagement','being pursued while kiting is not automatic evasion');
check(snapshots['posture-headon'].rows[0].threatAssessments[0].timeToRelationshipBreakSeconds!==null,'head-on geometry has finite relationship window');
const output={checks,passed:true,gameInputs:0,limits:['not a win-rate or survival test','no inbound shell/torpedo damage or obstacles','nominal outgoing damage is not an independent physics oracle'],
  warnings:report.results.flatMap(c=>c.summary.terminated?.reason.includes('boundary')?[{scene:c.scene.id,...c.summary.terminated}]:[])};
output.validationScope='causal_io_invariants_and_scenario_coverage_not_tactical_safety_acceptance';
output.unresolvedCloseEncounters=report.results.flatMap(c=>{
  const samples=c.rows.flatMap(r=>r.enemies.filter(e=>e.visible&&['Destroyer','Cruiser'].includes(e.kind)).map(e=>({t:r.t,target:e.id,range:Math.hypot(e.x-r.own.x,e.n-r.own.n)})));
  const closest=samples.sort((a,b)=>a.range-b.range)[0];
  return closest?.range<1.5?[{scene:c.scene.id,...closest,meaning:'point_blank_contact_no_incoming_torpedo_model_so_tactical_success_unproven'}]:[];
});
fs.writeFileSync('output/spawn-engagement-checks.json',JSON.stringify(output,null,2));console.log(JSON.stringify(output));
