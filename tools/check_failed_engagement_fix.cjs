/* Regression comparisons for the identified failure; not a survival certification. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {run,scenarios,postureSnapshots}=require('./rehearse_spawn_engagements.cjs');
const {SustainedPlanner:BaselinePlanner}=require('../output/failure-baseline/sustained_tactics.js');
const {metrics}=require('./explore_failed_engagement_controls.cjs');
const clone=x=>structuredClone(x),wrap=x=>(x%360+360)%360;
const base=scenarios().find(s=>s.id==='dd-with-opposite-bb-32');
function variants(){
  const out=[{id:'unchanged',scene:clone(base)}];
  const mirrored=clone(base);mirrored.own.x*=-1;mirrored.own.h=wrap(-mirrored.own.h);mirrored.destination.x*=-1;
  for(const e of mirrored.enemies){e.x*=-1;e.h=wrap(-e.h);}out.push({id:'mirrored',scene:mirrored});
  for(const factor of [.9,1.1]){const s=clone(base);s.enemies[0].speed*=factor;out.push({id:'dd-speed-'+factor,scene:s});}
  for(const factor of [.7,1.3]){
    const s=clone(base),e=s.enemies[0];e.health*=factor;e.hpAbsolute*=factor;
    if(factor>1){e.maxHealth*=factor;e.profile.binding.baseHealth*=factor;}else e.hp*=factor;
    out.push({id:'dd-health-'+factor,scene:s});
  }
  for(const range of [6,8]){const s=clone(base);s.enemies[0].spotRange=range;out.push({id:'dd-first-seen-'+range+'km',scene:s});}
  return out;
}
function reportRun(result){
  const changes=[];let previous=null;
  for(const r of result.rows){if(r.combo.target!==previous){changes.push({t:r.t,target:r.combo.target});previous=r.combo.target;}}
  const oscillations=changes.filter((r,i)=>i>=2&&r.target!==null&&r.target===changes[i-2].target&&r.t-changes[i-2].t<=30&&
    !result.events.some(e=>e.kind==='synthetic_removal'&&e.t>=changes[i-2].t&&e.t<=r.t));
  return {...metrics(result),removed:result.summary.removed,shortTargetOscillations:oscillations.length,
    outgoingAssumedMainDamage:result.events.filter(e=>e.kind==='synthetic_salvo').reduce((n,e)=>n+e.damage,0),
    firstDD:result.events.find(e=>e.kind==='first_contact'&&e.target==='A')?.t??null,
    firstBB:result.events.find(e=>e.kind==='first_contact'&&e.target==='B')?.t??null,
    initialTargetAfterDD:result.rows.find(r=>r.enemies.some(e=>e.id==='A'&&e.visible))?.combo.target??null,
    gameInputs:result.summary.gameInputs};
}
function main(){
  const checks=[],cases=[];const check=(name,fn)=>{try{fn();checks.push({name,passed:true});}catch(e){checks.push({name,passed:false,error:e.message});}};
  const selected=process.argv.includes('--quick')?variants().slice(0,1):variants();
  for(const v of selected){
    const before=run(v.scene,{plannerFactory:model=>new BaselinePlanner(model),salvoPolicy:'legacy'});
    const after=run(v.scene,{captureDecisions:true});
    const b=reportRun(before),a=reportRun(after);cases.push({id:v.id,baseline:b,current:a});
    check(v.id+': no game inputs',()=>assert.equal(a.gameInputs,0));
    check(v.id+': every strategic target is an observed or remembered contact',()=>{
      for(const s of after.decisionSamples){const target=s.decision.combo.target;if(target!==null)assert(s.observation.enemies.some(e=>e.id===target));}
    });
    check(v.id+': finite physical trajectory',()=>assert(after.rows.every(r=>Object.values(r.own).every(Number.isFinite))));
    check(v.id+': avoids the original sub-kilometer contact',()=>assert(a.minimumObservedDD===null||a.minimumObservedDD>1));
    check(v.id+': retains some main-gun opportunities',()=>assert(a.shots>0));
    if(v.id==='unchanged'){
      check('unchanged: baseline still reproduces the 0.813 km failure',()=>assert(Math.abs(b.minimumObservedDD-.8131607278272456)<1e-6));
      check('unchanged: meaningful clearance improvement',()=>assert(a.minimumObservedDD===null||a.minimumObservedDD>b.minimumObservedDD*2));
      check('unchanged: fewer main-target reversals',()=>assert(a.targetChanges<b.targetChanges));
      check('unchanged: no rapid A-B-A cycle without a confirmed removal',()=>assert.equal(a.shortTargetOscillations,0));
      check('unchanged: no added sustained near-BB broadside exposure',()=>assert(a.nearBBBroadsideSeconds<=b.nearBBBroadsideSeconds+2));
    }
  }
  const snapshots=postureSnapshots();
  check('same-direction pursuit remains a pursuit',()=>{
    const r=snapshots.find(x=>x.scene.id==='posture-pursuit').rows[0];assert.equal(r.mode,'pursue_small_craft');
    // feedback §31 (user ruling 12-09, terminal admission: "if the risk grows significantly, don't"): full speed ends
    // 4.0 km from the torpedo destroyer (terminal risk 41 > limit), so 3/4 speed closing at a forward angle is the
    // pursuit. Without __WP14_NO_TERMINAL_ADMISSION the planner picks gear 4. Still a forward, closing pursuit.
    assert(r.combo.gear>=3);assert(r.combo.mode!=='track'||r.combo.angle<90);
  });
  check('kiting while being chased remains viable',()=>{
    const r=snapshots.find(x=>x.scene.id==='posture-kite').rows[0];assert.equal(r.mode,'sustain_kiting_engagement');
  });
  if(fs.existsSync('output/failed-engagement-reverse-probes.json')){
    const probes=JSON.parse(fs.readFileSync('output/failed-engagement-reverse-probes.json','utf8')).probes;
    const p=at=>probes.find(p=>p.at===at&&p.gear===-1&&p.headingMode==='current'&&p.desiredTarget==='B');
    check('reverse is not instantaneous',()=>{assert(p(84.5).backwardAfter>20);assert(p(102.5).backwardAfter>30);});
    check('earlier reverse at a different posture can be worse',()=>assert(p(44.5).minimumObservedDD<p(84.5).minimumObservedDD));
  }
  const report={schema:1,passed:checks.every(c=>c.passed),checks,cases,clientInputs:0,
    acceptanceScope:'failure regression and causal/geometry controls, not torpedo impact or survival validation',
    limits:['Distances are observed in each branch; an unobserved destroyer is unknown, not proven absent.',
      'Damage, map, concealment and enemy commands remain synthetic assumptions.',
      'Near-BB broadside metric uses <=12km and axis angle>60 degrees as a diagnostic, not a universal damage rule.',
      'Branch evaluation may include environment outcomes after action, but decision inputs contain only observed/memorized contacts.']};
  fs.writeFileSync('output/failed-engagement-fix-checks.json',JSON.stringify(report,null,2));
  console.log(JSON.stringify({passed:report.passed,checks:checks.length,failed:checks.filter(c=>!c.passed),cases},null,2));
  if(!report.passed)process.exitCode=1;
}
module.exports={variants,reportRun};if(require.main===module)main();
