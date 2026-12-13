/* Synthetic open-water spawn-to-contact episodes. No client, OS input or replay mutation. */
const fs=require('node:fs');
const {SustainedPlanner,pressure,seedBank,trainBank,readyMounts,salvoReadiness,canBear,bearing,distance,signed,wrap,K,clone,inCommittedSector}=require('../wows_autopilot/sustained_tactics.js');
const model=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8')).model;
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x)),rad=x=>x*Math.PI/180;
function target(id,kind,x,n,h,speed,hp,extra={}){
  const maxHealth=kind==='Battleship'?97200:kind==='Cruiser'?50600:20900;
  return {id,kind,x,n,h,speed,yaw:0,active:true,visible:true,hp:100*hp/maxHealth,health:hp,hpAbsolute:hp,maxHealth,
    profile:{main:kind==='Battleship'?1:kind==='Cruiser'?.65:.3,brawl:kind==='Destroyer'?4:.7,
      closeRange:kind==='Destroyer'?8:9,range:20,maxSpeed:42,maxTurn:3,maxAcceleration:1.2,
      opportunity:1,torpedoCapable:kind==='Destroyer',binding:{kind,baseHealth:maxHealth}},
    spotRange:kind==='Destroyer'?7:kind==='Cruiser'?15:20,...extra};
}
function scenarios(){
  const make=(id,title,size,lane,type)=>{
    const x=lane*size*.18,scene={id,title,size,width:size,height:size,lane,type,duration:240,
      own:{id:'own',kind:'Battleship',x,n:-size*.36,h:0,speed:0},destination:{x,n:size*.06},enemies:[]};
    if(type==='chase')scene.enemies=[target('A','Battleship',x+size*.08,size*.28,0,12,97200)];
    if(type==='risk'){
      const a=target('A','Battleship',x+size*.07,size*.28,180,28,97200);a.profile.brawl=5;a.profile.closeRange=11;
      scene.enemies=[a,target('B','Battleship',x-size*.2,size*.32,160,24,97200)];
    }
    if(type==='sequence')scene.enemies=[target('A','Cruiser',x+size*.07,size*.19,180,12,4000),
      target('B','Cruiser',x+size*.10,size*.21,180,12,6000),target('C','Battleship',size*.38,size*.40,0,0,97200,{spotRange:100})];
    if(type.startsWith('dd')||type==='torp-ca'){
      const kind=type==='torp-ca'?'Cruiser':'Destroyer',hp=type==='dd-low'?1000:kind==='Cruiser'?39000:20900;
      const a=target('A',kind,x+size*.08,size*.28,180,kind==='Cruiser'?32:39,hp);
      a.profile.torpedoCapable=true;a.profile.brawl=4;
      scene.enemies=[a];
    }
    return scene;
  };
  const rows=[make('chase-left-36','36 km · 左线持续追击',36,-1,'chase'),
    make('risk-center-36','36 km · 中线迎敌，控制距离',36,0,'risk'),
    make('sequence-right-48','48 km · 右线连续处理后转场',48,1,'sequence'),
    make('dd-inbound-left-32','32 km · 左线满血驱逐舰接近',32,-1,'dd-inbound'),
    make('dd-away-left-32','32 km · 同一驱逐舰提前掉头',32,-1,'dd-away'),
    make('dd-low-left-32','32 km · 左线残血驱逐舰接近',32,-1,'dd-low'),
    make('torp-ca-right-36','36 km · 右线带雷巡洋舰接近',36,1,'torp-ca')];
  const lateCA=clone(rows[6]);lateCA.id='torp-ca-late-right-36';lateCA.title='36 km · 带雷巡洋舰7 km首次观测';lateCA.enemies[0].spotRange=7;rows.push(lateCA);
  const mirror=clone(rows[3]);mirror.id='dd-inbound-right-32';mirror.title='32 km · 右线镜像接近';mirror.lane=1;
  for(const e of [mirror.own,...mirror.enemies]){e.x=-e.x;e.h=wrap(-e.h);}mirror.destination.x=-mirror.destination.x;rows.push(mirror);
  const paired=clone(rows[3]);paired.id='dd-paired-approach-32';paired.title='32 km · 同出生对照：13节驱逐舰朝我';paired.type='paired-approach';
  paired.enemies[0].n=paired.size*.20;paired.enemies[0].speed=13;paired.destination.n=paired.size*.35;rows.push(paired);
  const retreat=clone(paired);retreat.id='dd-paired-chased-32';retreat.title='32 km · 同出生对照：13节驱逐舰背逃';retreat.type='paired-chased';retreat.enemies[0].h=0;rows.push(retreat);
  const crossfire=clone(rows[3]);crossfire.id='dd-with-opposite-bb-32';crossfire.title='32 km · 同出生对照：驱逐舰另一侧加入战列舰';crossfire.type='dd-with-opposite-bb';
  const bb=target('B','Battleship',crossfire.own.x-7.5,crossfire.size*.28,180,24,97200);bb.profile.main=2;bb.profile.brawl=2;crossfire.enemies.push(bb);rows.push(crossfire);
  return rows;
}
function observe(enemies,own,memory,now){
  const rows=[];
  for(const e of enemies){
    if(!e.active){memory.delete(e.id);continue;}
    if(distance(own,e)<=e.spotRange){
      const row=clone({...e,visible:true,hpAbsolute:e.health,hp:100*e.health/e.maxHealth,healthFraction:e.health/e.maxHealth,seenAt:now});
      memory.set(e.id,row);rows.push(row);
    }else if(memory.has(e.id)){
      const old=memory.get(e.id);rows.push({...clone(old),visible:false,speed:0,yaw:0,lastSpeed:old.speed,
        lastSeenAge:now-old.seenAt,uncertainty:.05+old.profile.maxSpeed*K*(now-old.seenAt)});
    }
  }
  return rows;
}
function forecastNavigation(planner,obs,combo){
  let own=clone(obs.own);const applied=clone(obs.applied),enemies=clone(obs.enemies),rows=[];
  for(let t=0;t<=60;t++){
    if(t%10===0)rows.push({t:obs.now+t,x:own.x,n:own.n});
    if(t===60)break;
    own=planner.advance(own,applied,enemies,combo,1);
    for(const e of enemies.filter(e=>e.visible)){e.x+=Math.sin(rad(e.h))*e.speed*K;e.n+=Math.cos(rad(e.h))*e.speed*K;}
  }
  return rows;
}
function postureSnapshots(){
  const make=(id,title,ownHeading,ownSpeed,enemyHeading,enemySpeed)=>{
    const planner=new SustainedPlanner(model),own=planner.motion.initial({id:'own',kind:'Battleship',x:0,n:0,h:ownHeading,speed:ownSpeed});
    const e=target('A','Destroyer',0,6.5,enemyHeading,enemySpeed,20900),relative=signed(bearing(own,e)-own.h);
    const commitment={target:'A',side:Math.sign(relative),mode:'track',angle:Math.abs(relative),gear:own.gear};
    const obs={now:0,own,bank:seedBank(model,relative),applied:{gear:own.gear,rudder:0},enemies:[e],commitment,
      healthFraction:1,duelStrength:1,bounds:16,mapBounds:{xmin:-16,xmax:16,nmin:-16,nmax:16},mainRangeKm:16,mainAmmo:'AP'};
    const decision=planner.decide(obs),combo=decision.combo;
    return {scene:{id,title,size:32,snapshotOnly:true,own,enemies:[e]},summary:{firstCombat:0,minVisibleDistance:6.5,gameInputs:0,terminated:null},events:[],
      rows:[{t:0,own:{x:own.x,n:own.n,h:own.h,speed:own.speed},enemies:[{id:e.id,kind:e.kind,x:e.x,n:e.n,h:e.h,speed:e.speed,health:e.health,visible:true,uncertainty:0}],
        combo,phase:decision.strategy.phase,mode:decision.strategy.mode,shots:0,urgent:decision.strategy.urgentContact||null,assessmentAt:0,
        threatAssessments:decision.strategy.threatAssessments||[],predicted:forecastNavigation(planner,obs,combo),engagementBasis:decision.strategy.engagementBasis||null,
        threatResponseDeferred:decision.strategy.threatResponseDeferredByEngagementBasis||false}],
      assumptions:['instantaneous synthetic posture comparison, not a spawn episode or actual battle record','same 6.5 km separation; labeled headings and speeds are scenario inputs']};
  };
  return [make('posture-pursuit','同距体位 · 我追敌逃',320,30,320,20),make('posture-kite','同距体位 · 我拖刀，对方追击',220,30,220,35),
    make('posture-headon','同距体位 · 双方对向接近',320,30,180,26),make('posture-flank','同距体位 · 对方高速斜切',220,30,235,40)];
}
function salvoGate(bank,relative,now,combo,{policy='shared',maxWait=2,inRange=true,sectorFits=true}={}){
  if(!['legacy','shared'].includes(policy))throw Error('salvo policy must be legacy or shared');
  if(policy==='shared'){
    const gate=salvoReadiness(model,bank,relative,now,maxWait);
    return {...gate,policy,canFire:inRange&&sectorFits&&gate.canFire};
  }
  // Preserve the original research runner exactly for frozen comparisons.
  const ready=inRange&&sectorFits?readyMounts(model,bank,relative,now):[];
  const barrels=ready.reduce((n,i)=>n+model.mounts[i].barrels,0);
  const arcBarrels=model.mounts.reduce((n,m)=>n+(canBear(m,relative)?m.barrels:0),0);
  return {policy,ready,barrels,arcBarrels,canFire:barrels>=4&&(barrels===8||arcBarrels<8||combo.mode==='escape')};
}
function run(scene,options={}){
  const planner=options.plannerFactory?options.plannerFactory(model):new SustainedPlanner(model),own0=planner.motion.initial(scene.own),enemies=clone(scene.enemies);
  let own=own0,combo=null,bank=options.initialBank?clone(options.initialBank):seedBank(model,0),decision=null,nextPlan=0,terminated=null,predicted=[];
  if(bank.length!==model.mounts.length||bank.some(b=>!Number.isFinite(b.yaw)||!Number.isFinite(b.readyAt)||typeof b.available!=='boolean'))
    throw Error('complete initial mount state required');
  const policyAt=t=>{const policy=typeof options.salvoPolicy==='function'?options.salvoPolicy(t):options.salvoPolicy??'shared';
    if(!['legacy','shared'].includes(policy))throw Error('salvo policy must be legacy or shared');return policy;};
  policyAt(0);
  const applied={gear:0,rudder:0},memory=new Map(),rows=[],events=[],seen=new Set(),pending=[],decisionSamples=[];
  let lastMode=null,lastTarget=null,lastPhase=null,lastSignature=null,lastPlanAt=null,shots=0,firstCombat=null,firstDanger=null,minDistance=Infinity;
  const command=Object.fromEntries(enemies.map(e=>[e.id,{h:e.h,speed:e.speed}]));
  let damage;try{damage=require('../wows_autopilot/engagement_damage.js');}catch{}
  for(let tick=0;tick<=scene.duration*2;tick++){
    const t=tick*.5;
    if(scene.type==='dd-away'&&!command.A.turned&&distance(own,enemies[0])<=8.5){command.A.h=0;command.A.turned=true;events.push({t,kind:'enemy_turn',target:'A',text:'A开始提前掉头；连续转向，无瞬移'});}
    for(const p of pending.filter(p=>!p.done&&p.at<=t)){
      p.done=true;const e=enemies.find(e=>e.id===p.target);if(e.active)e.health=Math.max(0,e.health-p.damage);
    }
    for(const e of enemies.filter(e=>e.active&&e.health<=0)){
      e.active=false;events.push({t,kind:'synthetic_removal',target:e.id,text:e.id+'在假设伤害反馈下归零'});nextPlan=t;
    }
    const observed=observe(enemies,own,memory,t);
    const signature=observed.filter(e=>e.visible).map(e=>e.id).sort().join(',');
    if(signature!==lastSignature){nextPlan=t;lastSignature=signature;}
    for(const e of observed.filter(e=>e.visible&&!seen.has(e.id))){seen.add(e.id);events.push({t,kind:'first_contact',target:e.id,distance:distance(own,e),text:'首次发现'+e.id});}
    if(t>=nextPlan){
      const obs={now:t,own:clone(own),bank:clone(bank),applied:clone(applied),enemies:observed,commitment:clone(combo),
        healthFraction:1,duelStrength:1,bounds:scene.size/2,mapBounds:{xmin:-scene.width/2,xmax:scene.width/2,nmin:-scene.height/2,nmax:scene.height/2},mainRangeKm:16,mainAmmo:'AP',navigationObjective:scene.destination};
      decision=planner.decide(obs);
      if(options.onDecision)decision=options.onDecision(clone(obs),decision,planner)||decision;
      if(options.captureDecisions)decisionSamples.push({t,observation:clone(obs),decision:clone({...decision,forecast:decision.forecast?{...decision.forecast,rows:[]}:null,currentForecast:null})});
      combo=clone(decision.combo);nextPlan=t+5;lastPlanAt=t;predicted=forecastNavigation(planner,obs,combo);
      if(decision.strategy.mode!==lastMode||combo.target!==lastTarget||decision.strategy.phase!==lastPhase){
        events.push({t,kind:'decision',target:combo.target,mode:decision.strategy.mode,phase:decision.strategy.phase,gear:combo.gear,text:decision.strategy.reason});
        lastMode=decision.strategy.mode;lastTarget=combo.target;lastPhase=decision.strategy.phase;
      }
      if(firstCombat===null&&decision.strategy.phase==='combat')firstCombat=t;
    }
    const focus=observed.find(e=>e.id===combo.target&&e.visible),p=pressure(own,observed);
    if(firstDanger===null&&p.total>2.2)firstDanger=t;
    minDistance=Math.min(minDistance,...observed.filter(e=>e.visible).map(e=>distance(own,e)));
    if(focus){
      const relative=signed(bearing(own,focus)-own.h);if(!inCommittedSector||inCommittedSector(relative,combo.side))trainBank(model,bank,relative,tick?.5:0);
      const gate=salvoGate(bank,relative,t,combo,{policy:policyAt(t),maxWait:options.maxSalvoWaitSeconds??planner.maxSalvoWaitSeconds??2,
        inRange:distance(own,focus)<=16,sectorFits:!inCommittedSector||inCommittedSector(relative,combo.side)});
      const {ready,barrels}=gate;
      if(!decision.strategy.withholdMainForEmergency&&gate.canFire){
        shots++;for(const i of ready)bank[i].readyAt=t+(gate.policy==='legacy'?27:bank[i].reloadSeconds||model.mounts[i].reloadSeconds||27);
        const hit=damageFor(damage,own,focus,{mainBarrelFraction:barrels/8,main:true});
        if(hit!==null)pending.push({at:t+Math.max(1,distance(own,focus)*.7),target:focus.id,damage:hit,done:false});
        events.push({t,kind:'synthetic_salvo',target:focus.id,barrels,damage:hit,salvoPolicy:gate.policy,text:'假设主炮反馈'});
      }
    }
    // One bank per side, one recipient per bank. No multi-target DPS multiplication.
    if(tick)for(const side of [-1,1]){
      const targets=observed.filter(e=>e.visible&&distance(own,e)<=12.5&&Math.sign(signed(bearing(own,e)-own.h))===side)
        .sort((a,b)=>(a.id===decision.strategy.urgentContact?-1:0)-(b.id===decision.strategy.urgentContact?-1:0)||distance(own,a)-distance(own,b));
      const e=targets[0];if(!e)continue;const amount=damageFor(damage,own,e,{main:false});
      if(amount!==null)enemies.find(q=>q.id===e.id).health=Math.max(0,enemies.find(q=>q.id===e.id).health-amount*.5);
    }
    if(tick%4===0||t===lastPlanAt||tick===scene.duration*2||!enemies.some(e=>e.active))rows.push({t,own:{x:own.x,n:own.n,h:own.h,speed:own.speed},
      enemies:observed.map(e=>({id:e.id,kind:e.kind,x:e.x,n:e.n,h:e.h,speed:e.speed,health:e.health,visible:e.visible,uncertainty:e.uncertainty||0})),
      combo:clone(combo),phase:decision.strategy.phase,mode:decision.strategy.mode,shots,pressure:p.total,
      urgent:decision.strategy.urgentContact||null,assessmentAt:lastPlanAt,threatAssessments:decision.strategy.threatAssessments||[],predicted,
      engagementBasis:decision.strategy.engagementBasis||null,threatResponseDeferred:decision.strategy.threatResponseDeferredByEngagementBasis||false});
    if(!enemies.some(e=>e.active)){terminated={t,reason:'synthetic_all_enemies_removed'};break;}
    if(tick===scene.duration*2)break;
    own=planner.advance(own,applied,observed,combo,.5);
    for(const e of enemies.filter(e=>e.active)){
      const desired=command[e.id],delta=clamp(signed(desired.h-e.h),-e.profile.maxTurn*.5,e.profile.maxTurn*.5);
      e.yaw=delta/.5;e.speed+=clamp(desired.speed*(1-.15*Math.abs(e.yaw)/e.profile.maxTurn)-e.speed,-e.profile.maxAcceleration*.5,e.profile.maxAcceleration*.5);
      e.x+=Math.sin(rad(e.h+delta/2))*e.speed*K*.5;e.n+=Math.cos(rad(e.h+delta/2))*e.speed*K*.5;e.h=wrap(e.h+delta);
    }
    if(Math.abs(own.x)>=scene.width/2-.3||Math.abs(own.n)>=scene.height/2-.3){terminated={t:t+.5,reason:'own_reaches_unmodelled_boundary'};break;}
    const outside=enemies.find(e=>e.active&&(Math.abs(e.x)>=scene.width/2-.3||Math.abs(e.n)>=scene.height/2-.3));
    if(outside){terminated={t:t+.5,reason:'enemy_reaches_unmodelled_boundary',target:outside.id};break;}
  }
  return {scene,rows,events,salvoPolicy:typeof options.salvoPolicy==='function'?'scheduled':options.salvoPolicy??'shared',
    ...(options.captureDecisions?{decisionSamples}:{}),summary:{firstCombat,firstDanger,minVisibleDistance:Number.isFinite(minDistance)?minDistance:null,shots,
    removed:enemies.filter(e=>!e.active).map(e=>e.id),terminated,damageModelPresent:!!damage,gameInputs:0},
    assumptions:['synthetic fractional spawn geometry; not verified spawn points on a named map',
      'open water; no islands, line-of-fire occlusion or navigation collision mesh',
      'visibility thresholds and far shared contact C are scenario observation assumptions, not actual ship concealment values',
      'one own ship and selected enemy contacts; no friendly screening or incoming shell/torpedo damage simulation',
      'expected outgoing damage is a declared policy hypothesis, not actual hits or a calibrated win/survival model',
      'enemy future command changes stay in environment; planner receives current visible observations and last-seen memory only']};
}
function damageFor(api,own,enemy,options){
  if(!api?.damageEstimate)return null;
  const relative=Math.abs(signed(bearing(own,enemy)-own.h));
  const r=api.damageEstimate(own,enemy,{mainInArc:options.main,mainBarrelFraction:options.mainBarrelFraction||0,
    mainFirstReadySeconds:0,mainAmmo:'AP',secondaryInArc:relative>=20&&relative<=160,secondaryAllocation:options.main?0:1});
  return options.main?r.nominalMainSalvoDamage:r.nominalSecondaryDps;
}
function main(){
  const chosen=scenarios().filter(s=>process.argv.length<3||process.argv.slice(2).includes(s.id)),results=[];
  for(const scene of chosen){const start=Date.now(),result=run(scene);results.push(result);console.log(JSON.stringify({id:scene.id,seconds:(Date.now()-start)/1000,...result.summary}));}
  const report={schema:1,kind:'synthetic_spawn_to_contact_closed_loop',gameInputs:0,results,snapshots:postureSnapshots()};
  fs.writeFileSync('output/spawn-engagement-rehearsal.json',JSON.stringify(report,null,2));
}
module.exports={scenarios,run,observe,postureSnapshots,salvoGate};if(require.main===module)main();
