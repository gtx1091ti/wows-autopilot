/* Counterfactual controls from captured OBSERVATIONS only; no unseen truth. */
const fs=require('node:fs');
const {run,scenarios}=require('./rehearse_spawn_engagements.cjs');
const {SustainedPlanner,bearing,distance,signed,axis,clone,K}=require('../output/failure-baseline/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const scene=scenarios().find(s=>s.id==='dd-with-opposite-bb-32');
function metrics(r){
  let dd=Infinity,bb=Infinity,bbFlank=0,targetChanges=0,last=null,lastT=null;
  for(const x of r.rows){
    const dt=lastT===null?0:x.t-lastT;lastT=x.t;
    if(last!==null&&last!==x.combo.target)targetChanges++;last=x.combo.target;
    for(const e of x.enemies.filter(e=>e.visible)){
      const d=distance(x.own,e);
      if(e.id==='A')dd=Math.min(dd,d);if(e.id==='B'){
        bb=Math.min(bb,d);if(d<=12&&axis(bearing(x.own,e)-x.own.h)>60)bbFlank+=dt;
      }
    }
  }
  return {minimumObservedDD:dd===Infinity?null:dd,minimumObservedBB:bb===Infinity?null:bb,nearBBBroadsideSeconds:bbFlank,targetChanges,shots:r.summary.shots};
}
function localRollout(obs,combo,horizon=90){
  const planner=new SustainedPlanner(model),applied=clone(obs.applied),enemies=clone(obs.enemies);
  let own=clone(obs.own),dd=Infinity,bb=Infinity,flank=0;
  for(let t=0;t<=horizon;t+=.5){
    for(const e of enemies.filter(e=>e.active)){
      const d=distance(own,e);if(e.id==='A')dd=Math.min(dd,d);
      if(e.id==='B'){bb=Math.min(bb,d);if(d<12&&axis(bearing(own,e)-own.h)>60)flank+=.5;}
    }
    own=planner.advance(own,applied,enemies,combo,.5);
    for(const e of enemies){e.x+=Math.sin(e.h*Math.PI/180)*e.speed*K*.5;e.n+=Math.cos(e.h*Math.PI/180)*e.speed*K*.5;}
  }
  return {combo,minimumObservedDD:dd===Infinity?null:dd,minimumObservedBB:bb===Infinity?null:bb,nearBBBroadsideSeconds:flank,terminalOwn:{x:own.x,n:own.n,h:own.h,speed:own.speed}};
}
function main(){
  if(process.argv.includes('--reverse')||process.argv.includes('--reverse-outcomes')){
    const outcomesOnly=process.argv.includes('--reverse-outcomes');
    const probes=[];
    for(const at of outcomesOnly?[84.5]:[44.5,84.5,102.5])for(const gear of outcomesOnly?[-1]:[0,-1])for(const headingMode of outcomesOnly?['current']:['current','north350','bisector'])for(const desiredTarget of ['B','A']){
      let anchored=null;
      const r=run(scene,{plannerFactory:m=>new SustainedPlanner(m),salvoPolicy:'legacy',captureDecisions:true,onDecision:(obs,d)=>{
        if(obs.now<at)return d;
        if(anchored===null)anchored=obs.own.h;
        const seen=obs.enemies.filter(e=>e.visible),target=seen.find(e=>e.id===desiredTarget)||seen.find(e=>e.id==='B')||seen[0];
        let heading=headingMode==='current'?anchored:350;
        if(headingMode==='bisector'){
          const sum=seen.reduce((s,e)=>{const b=bearing(obs.own,e)*Math.PI/180;return {x:s.x+Math.sin(b),n:s.n+Math.cos(b)};},{x:0,n:0});
          heading=(Math.atan2(sum.x,sum.n)*180/Math.PI+360)%360;
        }
        const side=Math.sign(signed(bearing(obs.own,target)-heading))||obs.commitment?.side||1;
        return {...d,combo:{target:target.id,side,mode:'heading',heading,gear},strategy:{...d.strategy,withholdMainForEmergency:false,mode:'explicit_counterfactual_reverse_or_stop'}};
      }});
      const first=r.rows.find(x=>x.t>=at),stopped=r.rows.find(x=>x.t>=at&&x.own.speed<.2),backward=r.rows.find(x=>x.t>=at&&x.own.speed< -1),reverseEstablished=r.rows.find(x=>x.t>=at&&x.own.speed< -8);
      probes.push({at,gear,headingMode,desiredTarget,...metrics(r),
        initialSpeed:first?.own.speed,initialHeading:first?.own.h,
        stopAfter:stopped?stopped.t-at:null,backwardAfter:backward?backward.t-at:null,reverseEightKnotsAfter:reverseEstablished?reverseEstablished.t-at:null,
        outgoingAssumedMainDamage:r.events.filter(e=>e.kind==='synthetic_salvo').reduce((s,e)=>s+e.damage,0),
        syntheticRemovals:r.events.filter(e=>e.kind==='synthetic_removal'),remainingObserved:r.rows.at(-1).enemies.map(e=>({id:e.id,health:e.health,visible:e.visible})),
        seenDDAt:r.events.find(e=>e.kind==='first_contact'&&e.target==='A')?.t??null,
        firstDecision:r.decisionSamples.find(x=>x.t>=at)?.decision.combo});
    }
    fs.writeFileSync('output/failed-engagement-reverse-'+(outcomesOnly?'outcomes':'probes')+'.json',JSON.stringify({gameInputs:0,probes,assumptions:'Candidate headings/telegraphs are explicit branches; only currently observed enemies enter the bisector or target selection. No incoming damage model.'},null,2));
    console.log(JSON.stringify(probes.sort((a,b)=>b.minimumObservedDD-a.minimumObservedDD),null,2));return;
  }
  const baseline=run(scene,{plannerFactory:m=>new SustainedPlanner(m),salvoPolicy:'legacy',captureDecisions:true});
  const states=baseline.decisionSamples.filter(r=>[19.5,69.5,89.5,99.5,102.5,107.5,112.5,122.5].includes(r.t));
  const local=states.map(row=>{
    const all=[];
    for(const gear of [0,1,2,3,4])for(let heading=0;heading<360;heading+=15){
      const focus=row.observation.enemies.find(e=>e.id==='A')||row.observation.enemies[0];
      const side=Math.sign(signed(bearing(row.observation.own,focus)-heading))||1;
      all.push(localRollout(row.observation,{target:focus.id,side,mode:'heading',heading,gear}));
    }
    const selected=all.filter(x=>x.nearBBBroadsideSeconds<=10).sort((a,b)=>(b.minimumObservedDD||0)-(a.minimumObservedDD||0)).slice(0,8);
    return {t:row.t,observedIds:row.observation.enemies.map(e=>e.id),own:row.observation.own,selected,
      limits:'90s constant observed enemy velocities; no unseen DD before first contact; navigation-only, no damage credit'};
  });
  const branches=[];
  for(const at of [89.5,102.5,107.5,112.5])for(const heading of [135,150,165,180,195]){
    const r=run(scene,{plannerFactory:m=>new SustainedPlanner(m),salvoPolicy:'legacy',onDecision:(obs,d)=>{
      if(obs.now<at||obs.now>at+55)return d;
      const e=obs.enemies.find(e=>e.id==='A'&&e.visible)||obs.enemies.find(e=>e.id==='B'&&e.visible);
      const side=Math.sign(signed(bearing(obs.own,e)-heading))||obs.commitment?.side||1;
      return {...d,combo:{target:e.id,side,mode:'heading',heading,gear:4},strategy:{...d.strategy,withholdMainForEmergency:false,mode:'explicit_counterfactual_turn_segment'}};
    }});
    branches.push({at,heading,holdSeconds:55,...metrics(r)});
  }
  const report={baseline:metrics(baseline),local,branches,gameInputs:0,
    limits:['Explicit controls are comparison probes, not deployed policy.','Before DD is observed, no branch is allowed to aim at or use its hidden position.','Branch headings are enumerated alternatives, not inferred from undisclosed DD.','No inbound torpedo or shell hit simulation.']};
  fs.writeFileSync('output/failed-engagement-control-exploration.json',JSON.stringify(report,null,2));
  console.log(JSON.stringify({baseline:report.baseline,branches:branches.sort((a,b)=>b.minimumObservedDD-a.minimumObservedDD).slice(0,8)},null,2));
}
module.exports={metrics,localRollout};if(require.main===module)main();
