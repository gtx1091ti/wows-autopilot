/* Closed-loop research episodes. Enemy commands belong to the environment only. */
const fs=require('node:fs');
const {SustainedPlanner,pressure,mainQuality,seedBank,trainBank,readyMounts,canBear,comboKey,intentKey,bearing,distance,signed,wrap,K,clone}=require('../wows_autopilot/sustained_tactics.js');
const input=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8')),model=input.model;
function enemy(id,x,n,h,speed,profile={}){return {id,x,n,h,speed,yaw:0,active:true,visible:true,hp:100,
  profile:{main:1,brawl:.4,closeRange:8,range:20,opportunity:1,maxTurn:2,maxAcceleration:.5,...profile}};}
function base(){return {own:{id:'own',x:0,n:-5,h:333,speed:26,kind:'Battleship'},healthFraction:.8,duelStrength:1,bounds:24,
  enemies:[enemy('A',-1.709,8.829,324,22),enemy('B',2.676,3.124,334,26,{main:.45,brawl:.2}),enemy('C',-6.175,10.222,324,18)],
  initial:{target:'B',side:1,angle:40,mode:'track',gear:3},duration:180,events:[]};}
function scenarios(){
  const b=base(),turn={at:35,id:'C',heading:214,speed:24,label:'C开始掉头接近'};
  const make=(id,title,changes={})=>({...clone(b),id,title,...changes});
  const normal=make('stable','同航稳定：持续对B交战');
  const far=make('turn-far','C远距离掉头：预警后调整',{events:[turn]});far.enemies[2].x=-8;far.enemies[2].n=16;
  const near=make('turn-near','C近距离回头：窗口显著缩短');Object.assign(near.enemies[2],{x:-3.5,n:3.5,h:214,speed:24});
  const returnAway=make('turn-away','C掉头后又退出：避免长期过度反应',{events:[turn,{at:105,id:'C',heading:20,speed:26,label:'C改变计划，向外离开'}]});
  const strong=make('brawler','B近战强：保持对手，优先控制距离');strong.enemies[1].profile={...strong.enemies[1].profile,main:1.5,brawl:4,closeRange:9};
  strong.enemies[1].speed=18;
  const strongWrong=clone(strong);strongWrong.id='wrong-side';strongWrong.title='左舷承诺与强B冲突：评估重组';strongWrong.initial={target:'C',side:-1,angle:38,mode:'track',gear:3};strongWrong.own.h=15;
  const weak=make('weak-confirmed','B确实被消灭：确认后再解除该侧威胁',{events:[turn],feedback:'landed'});weak.enemies[1].hp=6;
  const missed=clone(weak);missed.id='weak-missed';missed.title='B未被消灭：不能按预想消除威胁';missed.feedback='missed';
  const low=make('low-health','己方余量低：降低继续单挑的意愿',{healthFraction:.22,events:[turn]});
  const cross=make('already-crossfire','已经被夹击：比较减险，不谎称安全');Object.assign(cross.enemies[0],{x:0,n:3,h:180,speed:20});Object.assign(cross.enemies[2],{x:-8,n:-5,h:90,speed:24});
  const chase=make('fast-chaser','对手更快：单纯背向撤退未必能脱离',{events:[{at:20,id:'C',pursue:true,speed:36,label:'C高速追赶我舰'}]});
  Object.assign(chase.enemies[2],{x:-5,n:3,h:180,speed:30});
  const mirror=clone(far);mirror.id='mirror';mirror.title='左右镜像：决策不应偏爱固定一舷';
  mirror.own.x=-mirror.own.x;mirror.own.h=wrap(-mirror.own.h);mirror.initial.side=-mirror.initial.side;
  for(const e of mirror.enemies){e.x=-e.x;e.h=wrap(-e.h);}for(const e of mirror.events)if(e.heading!==undefined)e.heading=wrap(-e.heading);
  const duel=make('one-opponent','一对一：没有第三人时保持稳定输出');duel.enemies=duel.enemies.filter(e=>e.id==='B');
  const two=clone(far);two.id='two-opponents';two.title='一对二：第三人规则不依赖敌人数量';two.enemies=two.enemies.filter(e=>e.id!=='A');
  const five=make('five-opponents','一对五：人数多，但远敌未必能有效介入');
  five.enemies.push(enemy('D',15,15,0,12),enemy('E',-18,17,0,10));
  const reinforce=clone(far);reinforce.id='reinforcement';reinforce.title='新敌舰被发现：重新检查原来的单挑关系';
  const d=enemy('D',10,4,250,25,{main:1.3});d.revealed=false;reinforce.enemies.push(d);
  reinforce.events.push({at:70,id:'D',revealed:true,label:'D首次进入已知战场'});
  const lost=clone(normal);lost.id='target-lost';lost.title='B暂时消失：停止瞄准，保留威胁区域';
  lost.events=[{at:50,id:'B',visible:false,label:'B失去可见观测'},{at:90,id:'B',visible:true,label:'B重新可见'}];
  const hiddenRush=clone(lost);hiddenRush.id='hidden-rush';hiddenRush.title='失联期间B转向接近：不能忽视未见威胁';
  hiddenRush.events.splice(1,0,{at:55,id:'B',pursue:true,speed:35,label:'B在不可见时改变运动（环境真值）'});
  const hiddenStrong=clone(lost);hiddenStrong.id='hidden-strong';hiddenStrong.title='强敌近处失联：保留交战关系不能变成盲目等待';
  Object.assign(hiddenStrong.enemies[1],{x:3,n:1,speed:25});hiddenStrong.enemies[1].profile={...hiddenStrong.enemies[1].profile,main:2,brawl:3};
  hiddenStrong.events=[{at:5,id:'B',visible:false,label:'近处强敌B失去观测'},{at:10,id:'B',pursue:true,speed:35,label:'B在不可见时转向接近（环境真值）'},{at:55,id:'B',visible:true,label:'B重新可见'}];
  const eight=clone(five);eight.id='eight-opponents';eight.title='一对八：远近威胁分层，避免按人数一刀切';
  eight.enemies.push(enemy('F',18,17,0,8),enemy('G',-20,20,20,8),enemy('H',14,19,340,8));
  const crowded=clone(eight);crowded.id='eight-active';crowded.title='一对八的近处增压：不能把多打一人当成可持续单挑';
  Object.assign(crowded.enemies[3],{x:7,n:2,h:240,speed:20});Object.assign(crowded.enemies[4],{x:-8,n:1,h:120,speed:22});
  const damaged=clone(normal);damaged.id='mount-damaged';damaged.title='一门炮塔失效：维持最大可用火力，不等待不存在的八炮';
  damaged.events=[{at:60,ownMountDisabled:0,label:'一门主炮炮塔失效（情境输入）'}];
  const reentry=clone(duel);reentry.id='reentry';reentry.title='退出高压区以后：重新寻找可持续交战，而非一直逃';
  reentry.own.h=180;reentry.initial={target:'B',side:1,mode:'escape',heading:180,gear:3};reentry.duration=300;
  Object.assign(reentry.enemies[0],{x:2,n:16,h:0,speed:6});reentry.enemies[0].profile.main=.3;
  return [normal,far,near,returnAway,strong,strongWrong,weak,missed,low,cross,chase,mirror,duel,two,five,reinforce,lost,hiddenRush,hiddenStrong,eight,crowded,damaged,reentry];
}
function publicEnemies(truth,memory=null,now=0){
  const rows=[];
  for(const e of truth){
    if(e.revealed===false)continue;
    if(e.visible===false&&memory){
      const old=memory.get(e.id);if(old)rows.push({...clone(old),visible:false,speed:0,yaw:0,
        lastSpeed:old.speed,lastSeenAge:Math.max(0,now-old.seenAt),
        uncertainty:(old.profile.maxSpeed||35)*K*Math.max(0,now-old.seenAt)+.05});
      continue;
    }
    const {id,x,n,h,speed,yaw,active,visible,hp,profile}=e;
    const row=clone({id,x,n,h,speed,yaw,active,visible,hp,profile});
    rows.push(row);if(memory)memory.set(id,{...clone(row),seenAt:now});
  }
  return rows;
}
function advanceEnemies(truth,commands,own,dt){
  for(const e of truth.filter(e=>e.active)){
    const command=commands[e.id];const desired=command.pursue?bearing(e,own):command.h;
    const delta=Math.max(-e.profile.maxTurn*dt,Math.min(e.profile.maxTurn*dt,signed(desired-e.h)));
    e.yaw=delta/dt;const desiredSpeed=command.speed*(1-.15*Math.abs(e.yaw)/e.profile.maxTurn);
    e.speed+=Math.max(-e.profile.maxAcceleration*dt,Math.min(e.profile.maxAcceleration*dt,desiredSpeed-e.speed));
    const mid=(e.h+delta*.5)*Math.PI/180;e.x+=Math.sin(mid)*e.speed*K*dt;e.n+=Math.cos(mid)*e.speed*K*dt;e.h=wrap(e.h+delta);
  }
}
function run(scene,policy='adaptive',options={}){
  const planner=new SustainedPlanner(model,{horizon:options.horizon||70,motionFactors:options.motionFactors});let own=planner.motion.initial(scene.own),enemies=clone(scene.enemies);
  let combo=clone(scene.initial),bank=seedBank(model,bearing(own,enemies.find(e=>e.id===combo.target))-own.h);
  const commands=Object.fromEntries(enemies.map(e=>[e.id,{h:e.h,speed:e.speed,pursue:false}]));
  const applied={gear:own.gear,rudder:0},rows=[],decisions=[],events=[],projectiles=[],memory=new Map();
  const truthMotion=new SustainedPlanner(options.truthModel||model).motion;
  const flow=Object.fromEntries(enemies.map(e=>[e.id,{h:e.h,speed:e.speed}]));
  let nextPlan=0,pressureIntegral=0,opportunity=0,shotCount=0,fullCount=0,switches=0,modeChanges=0,lastStrategy=null;
  let termination=null;
  const duration=options.duration||scene.duration;
  for(let tick=0;tick<=duration*2;tick++){
    const t=tick*.5;
    if(termination){
      const p=pressure(own,enemies);
      rows.push({t,own:{x:own.x,n:own.n,h:own.h,speed:own.speed},enemies:publicEnemies(enemies,memory,t),combo:clone(combo),
        strategy:'motion_trial_ended',pressure:p.total,pressureIntegral,opportunity,shots:shotCount,fullSalvos:fullCount,threats:p.threats,bank:clone(bank)});
      break;
    }
    for(const ev of scene.events.filter(e=>e.at===t)){
      if(ev.ownMountDisabled!==undefined){bank[ev.ownMountDisabled].available=false;nextPlan=t;}
      if(ev.heading!==undefined)commands[ev.id].h=ev.heading;
      if(ev.speed!==undefined)commands[ev.id].speed=ev.speed;
      if(ev.pursue!==undefined)commands[ev.id].pursue=ev.pursue;
      for(const field of ['visible','revealed'])if(ev[field]!==undefined){enemies.find(e=>e.id===ev.id)[field]=ev[field];nextPlan=t;}
      events.push({t,kind:'environment',label:ev.label});
    }
    for(const pending of projectiles.filter(p=>!p.delivered&&p.arrival<=t)){
      pending.delivered=true;const target=enemies.find(e=>e.id===pending.target);
      if(scene.feedback==='landed'&&target.active){target.hp=Math.max(0,target.hp-pending.syntheticDamage);if(!target.hp){target.active=false;events.push({t,kind:'confirmed_removed',target:target.id,label:target.id+'的消失已确认'});nextPlan=t;}}
      if(scene.feedback==='missed')events.push({t,kind:'miss_feedback',target:target.id,label:'本轮没有消灭'+target.id});
    }
    for(const e of enemies.filter(e=>e.active&&e.visible!==false&&e.revealed!==false)){
      const anchor=flow[e.id];
      if(Math.abs(signed(e.h-anchor.h))>=15||Math.abs(e.speed-anchor.speed)>=6){
        events.push({t,kind:'flow_change',target:e.id,label:e.id+'持续运动发生明显改变'});
        flow[e.id]={h:e.h,speed:e.speed};nextPlan=Math.min(nextPlan,t);
      }
    }
    const observed=publicEnemies(enemies,memory,t);
    if(t>=nextPlan&&observed.some(e=>e.active)){
      const obs={now:t,own:clone(own),enemies:observed,bank:clone(bank),applied:clone(applied),commitment:clone(combo),
        healthFraction:scene.healthFraction,duelStrength:scene.duelStrength,bounds:scene.bounds};
      let decision;
      if(policy==='adaptive')decision=planner.decide(obs);
      else if(policy==='greedy'){
        const candidates=observed.filter(e=>e.active&&e.visible!==false&&distance(own,e)<=16).sort((a,b)=>mainQuality(b,own)-mainQuality(a,own));
        const e=candidates[0]||observed.find(e=>e.active&&e.visible!==false);decision={combo:e?{target:e.id,side:Math.sign(signed(bearing(own,e)-own.h))||1,mode:'track',angle:38,gear:3}:
          {target:null,side:combo.side,mode:'heading',heading:own.h,gear:applied.gear},reason:'current_target_geometry_only',strategy:{mode:'greedy'}};
      }else{
        let continued=clone(combo);
        if(!observed.some(e=>e.id===combo.target&&e.active)){
          const remaining=observed.filter(e=>e.active&&e.visible!==false&&Math.sign(signed(bearing(own,e)-own.h))===combo.side)
            .sort((a,b)=>mainQuality(b,own)-mainQuality(a,own));
          continued=remaining.length?{...combo,target:remaining[0].id}:{target:null,side:combo.side,mode:'heading',heading:own.h,gear:applied.gear};
        }
        decision={combo:continued,reason:'retain_tactic_replace_confirmed_removed_target',strategy:{mode:'fixed'}};
      }
      if(decision.combo.side!==combo.side)switches++;
      if(intentKey(decision.combo)!==intentKey(combo))modeChanges++;
      combo=clone(decision.combo);
      if(decision.strategy.mode!==lastStrategy){events.push({t,kind:'strategy',label:decision.strategy.mode,reason:decision.strategy.reason});lastStrategy=decision.strategy.mode;}
      decisions.push({t,combo:clone(combo),reason:decision.reason,strategy:decision.strategy,
        forecast:decision.forecast?{score:decision.forecast.score,firstIntervention:decision.forecast.firstIntervention,firstDanger:decision.forecast.firstDanger,firstUseful:decision.forecast.firstUseful}:null,
        alternatives:decision.alternativeCount||1});nextPlan=t+5;
    }
    const focus=observed.find(e=>e.id===combo.target&&e.active&&e.visible!==false),p=pressure(own,enemies);
    pressureIntegral+=p.total*(tick?.5:0);
    if(focus){
      const relative=signed(bearing(own,focus)-own.h);if(tick)trainBank(model,bank,relative,.5);
      const ready=distance(own,focus)<=16?readyMounts(model,bank,relative,t):[];
      const barrels=ready.reduce((n,k)=>n+model.mounts[k].barrels,0);
      const operational=bank.reduce((n,b,i)=>n+(b.available!==false?model.mounts[i].barrels:0),0);
      const arc=bank.reduce((n,b,i)=>n+(b.available!==false&&canBear(model.mounts[i],relative)?model.mounts[i].barrels:0),0);
      if(barrels>0&&barrels>=Math.min(4,operational)&&(barrels===operational||arc<operational||combo.mode==='escape')){
        for(const i of ready)bank[i].readyAt=t+(bank[i].reloadSeconds||27);
        const value=barrels/8*mainQuality(focus,own);opportunity+=value;shotCount++;if(barrels===8)fullCount++;
        events.push({t,kind:'salvo',target:focus.id,barrels,label:`${barrels}炮机会→${focus.id}`});
        projectiles.push({target:focus.id,arrival:t+Math.max(1,distance(own,focus)*.5),syntheticDamage:value*16,delivered:false});
      }
    }
    if(tick%2===0)rows.push({t,own:{x:own.x,n:own.n,h:own.h,speed:own.speed},enemies:clone(observed),combo:clone(combo),
      strategy:lastStrategy,pressure:p.total,pressureIntegral,opportunity,shots:shotCount,fullSalvos:fullCount,
      threats:p.threats,bank:clone(bank)});
    if(tick===duration*2)break;
    const wish=planner.command(own,observed,combo);
    if(applied.gear!==wish.gear)applied.gear+=Math.sign(wish.gear-applied.gear);
    else if(applied.rudder!==wish.rudder)applied.rudder+=Math.sign(wish.rudder-applied.rudder);
    own=truthMotion.step(own,applied.gear,applied.rudder,.5);advanceEnemies(enemies,commands,own,.5);
    if(Math.abs(own.x)>scene.bounds-.3||Math.abs(own.n)>scene.bounds-.3){
      own.x=Math.max(-scene.bounds+.3,Math.min(scene.bounds-.3,own.x));own.n=Math.max(-scene.bounds+.3,Math.min(scene.bounds-.3,own.n));own.speed=0;
      termination={t:t+.5,reason:'map_boundary'};events.push({t:t+.5,kind:'boundary',label:'到达地图边界，停止该分支外推'});
    }
  }
  return {policy,rows,events,decisions,summary:{pressureIntegral,opportunity,shotCount,fullCount,sideSwitches:switches,combinationChanges:modeChanges,
    confirmedRemoved:enemies.filter(e=>!e.active).map(e=>e.id),position:{x:own.x,n:own.n},termination,gameInputs:0},
    assumptions:['pressure is an uncalibrated relative index, not damage or survival probability',
      'shot opportunity assumes a valid aiming solution; no actual shells or dispersion are simulated',
      'landed/missed feedback branches are declared synthetic outcomes, not forecasts known to the planner',
      'initial turret orientations are seeded once; thereafter traverse and reload persist across decisions',
      'open water; no live enemy controls, exact armor penetration or real telemetry used']};
}
function main(){
  const ids=process.argv.slice(2),chosen=scenarios().filter(s=>!ids.length||ids.includes(s.id));
  const results=[];
  for(const scene of chosen){
    const start=Date.now();const policies=['adaptive','fixed','greedy'].map(p=>run(scene,p));
    results.push({scene,policies});console.log(JSON.stringify({id:scene.id,seconds:(Date.now()-start)/1000,results:policies.map(p=>({policy:p.policy,...p.summary}))}));
  }
  const file=ids.length?'output/sustained-rehearsal-subset.json':'output/sustained-rehearsal.json';
  fs.writeFileSync(file,JSON.stringify({kind:'offline_closed_loop_research',results,gameInputs:0},null,2));
}
module.exports={scenarios,run,publicEnemies,advanceEnemies,model};
if(require.main===module)main();
