/* Offline board planner. Geometry preferences are not expected damage or immunity.
   Own propulsion/steering follows the local control_rollout/propulsion equations;
   enemies retain their supplied speed and heading. No game input dependencies. */
(function(root){
  'use strict';
  const K=.0026854,rad=x=>x*Math.PI/180,deg=x=>x*180/Math.PI;
  const clamp=(x,a,b)=>Math.max(a,Math.min(b,x)),wrap=x=>(x%360+360)%360,signed=x=>wrap(x+180)-180;
  const axis=x=>Math.min(Math.abs(signed(x)),180-Math.abs(signed(x)));
  const bearing=(a,b)=>wrap(deg(Math.atan2(b.x-a.x,b.n-a.n)));
  const point=(s,t)=>({...s,x:s.x+Math.sin(rad(s.h))*s.speed*K*t,n:s.n+Math.cos(rad(s.h))*s.speed*K*t});
  function create(model){
    const p=model.motion,engine=p.propulsion;
    const shared=model.sharedMotion?require('./shared_motion.js').createDynamics(model.sharedMotion):null;
    function inside(a,s,e,full=false){return s===e?full:wrap(a-s)<=wrap(e-s);}
    function guns(a){return model.mounts.reduce((sum,m)=>sum+(inside(wrap(a-m.base),...m.sector,true)&&!m.dead.some(z=>inside(wrap(a-m.base),...z))?m.barrels:0),0);}
    function pose(own,enemy,t){
      const e=point(enemy,t),b=bearing(own,e),distance=Math.hypot(e.x-own.x,e.n-own.n),relative=signed(b-own.h);
      const enemyAngle=axis(bearing(e,own)-e.h),ownAngle=axis(relative),barrels=distance<=16?guns(relative):0;
      let quality=enemy.kind==='Battleship'?.25+.75*clamp((enemyAngle-30)/45,0,1):
        enemy.kind==='Cruiser'?.5+.7*clamp((enemyAngle-25)/50,0,1):.55;
      const part=enemy.kind==='Destroyer'?'中段上层':enemyAngle>45?'侧面主装甲带／上装甲带':enemy.kind==='Battleship'?'上层建筑':'船头／船尾低位';
      return {...e,bearing:b,distance,relative,enemyAngle,ownAngle,barrels,quality,part,
        opportunity:barrels===8&&enemyAngle>45,threat:enemy.kind==='Battleship'&&distance<=20};
    }
    function initial(s){
      const gear=s.speed<-.1?-1:s.speed<.1?0:[1,2,3,4].reduce((a,b)=>Math.abs(engine.max_forward*b/4-s.speed)<Math.abs(engine.max_forward*a/4-s.speed)?b:a);
      const base={...s,speed:s.speed,h:wrap(s.h),rudder:0,yaw:0,power:s.speed>=0?engine.power_forward*(s.speed/engine.max_forward)**2:-engine.power_reverse*(s.speed/engine.max_reverse)**2,gear,down:false};
      return shared?{...base,rudder:s.rudder??0,yaw:s.yaw??0,power:s.power??base.power,gear:s.gear??gear,down:s.down??false,
        enginePreviousGear:s.enginePreviousGear??s.gear??gear,courseSlip:s.courseSlip??0,turnDrag:s.turnDrag??0,cruising:s.cruising??false}:base;
    }
    function step(old,gear,rudderCommand,dt){
      if(shared){
        const next=shared.integrate({x:old.x,north:old.n,heading_deg:old.h,speed_knots:old.speed,rudder_fraction:old.rudder,
          yaw_rate_deg_s:old.yaw,engine_power:old.power,engine_previous_gear:old.enginePreviousGear,engine_downshift:old.down,
          course_slip_deg:old.courseSlip,turn_drag_fraction:old.turnDrag,engine_cruising:old.cruising,
          boost_remaining_s:old.boostRemainingS,engine_rebuilding:old.rebuilding},{telegraph:gear,rudder:rudderCommand},dt);
        return {...old,x:next.x,n:next.north,h:next.heading_deg,speed:next.speed_knots,rudder:next.rudder_fraction,yaw:next.yaw_rate_deg_s,
          power:next.engine_power,gear,enginePreviousGear:next.engine_previous_gear,down:next.engine_downshift,
          courseSlip:next.course_slip_deg,turnDrag:next.turn_drag_fraction,cruising:next.engine_cruising,
          boostRemainingS:next.boost_remaining_s,rebuilding:next.engine_rebuilding};
      }
      const s={...old};s.rudder+=clamp(rudderCommand/2-s.rudder,-p.rudder_rate_per_second*dt,p.rudder_rate_per_second*dt);
      const dragMultiplier=1/(1-p.full_rudder_speed_loss*Math.abs(s.rudder))**2;
      if(gear<s.gear&&gear>0)s.down=true;else if(gear>s.gear)s.down=false;
      const limit=gear>=0?gear/4*engine.max_forward:-engine.max_reverse;let remaining=dt,travel=0;
      while(remaining>1e-10){
        const tick=Math.min(.01,remaining);let direction=0;
        if(limit>s.speed){s.power=Math.min(Math.max(s.power,0)+tick*engine.power_forward/engine.spool_forward,engine.power_forward*(s.down?(gear/4)**2:1));direction=1;}
        else if(limit<s.speed){s.power=Math.max(Math.min(s.power,0)-tick*engine.power_reverse/engine.spool_reverse,-engine.power_reverse);direction=-1;}
        else s.power=s.speed>=0?engine.power_forward*(gear/4)**2:-engine.power_reverse;
        let drag=-s.speed*Math.abs(s.speed)/(s.speed>0?engine.max_forward**2:engine.max_reverse**2)*(s.speed>0?engine.power_forward:engine.power_reverse);
        if(s.speed>0)drag*=dragMultiplier;
        let acceleration=(s.power+drag)*(dragMultiplier>1?1:Math.abs(direction));
        if(s.speed>=0&&s.speed<engine.boost_limit_forward&&s.power>0)acceleration=engine.power_forward*engine.boost_forward+drag;
        else if(s.speed<=0&&s.speed>-engine.boost_limit_reverse&&s.power<0)acceleration=-engine.power_reverse*engine.boost_reverse+drag;
        let next=s.speed+tick*acceleration;
        if(((limit<next&&direction===1)||(limit>next&&direction===-1))&&s.power*next>0)next=limit;
        if(Math.abs(next-limit)<.055&&Math.abs(acceleration)<.25)next=limit;
        travel+=(s.speed+next)*.5*K*tick;s.speed=next;remaining-=tick;
      }
      const effective=Math.sign(s.rudder)*Math.abs(s.rudder)**p.rudder_exponent;
      const yawGoal=deg(s.speed*K/p.turning_radius_km)*effective;
      s.yaw=yawGoal+(old.yaw-yawGoal)*Math.exp(-dt/p.yaw_tau);
      s.h=wrap(old.h+(old.yaw+s.yaw)*.5*dt);
      const course=old.h+(old.yaw+s.yaw)*.25*dt-(old.yaw+s.yaw)*.5*p.course_lag_seconds;
      s.x+=Math.sin(rad(course))*travel;s.n+=Math.cos(rad(course))*travel;s.gear=gear;
      return s;
    }
    function corridor(threats){
      if(threats.length<2)return true;
      // Modulo 180, each allowed interval is an arc of width 60. If their
      // intersection exists, an interval boundary belongs to it as well.
      return threats.some(e=>[e.bearing-30,e.bearing+30].some(h=>threats.every(q=>axis(q.bearing-h)<=30+1e-8)));
    }
    function simulate(own,enemies,control,target,horizon){
      let s=initial(own),appliedRudder=0,appliedGear=s.gear,nextInput=.5;
      let risk=0,peak=0,crossfire=0,collision=0,reward=0,fullSeconds=0,sideSeconds=0,firstRisk=null,firstFull=null;
      let intervals=[],open=null;const rows=[];let steeringChanges=0;
      for(let tick=0;tick<=horizon*4;tick++){
        const t=tick*.25,poses=enemies.map(e=>pose(s,e,t)),threats=poses.filter(e=>e.threat),focus=poses.find(e=>e.id===target?.id);
        const exposure=Math.max(0,...threats.map(e=>e.ownAngle));peak=Math.max(peak,exposure);
        const inCrossfire=!corridor(threats);
        if(exposure>30+1e-8&&firstRisk===null)firstRisk=t;
        const full=!!focus&&focus.barrels===8;
        if(full&&open===null)open=t;
        if((!full||tick===horizon*4)&&open!==null){intervals.push([open,full?t:Math.max(open,t-.25)]);open=null;}
        if(full&&firstFull===null)firstFull=t;
        if(tick){
          risk+=threats.reduce((a,e)=>a+Math.max(0,e.ownAngle-30)**2,0)*.25;crossfire+=inCrossfire?.25:0;
          if(s.x<.3||s.x>23.7||s.n<.3||s.n>23.7||poses.some(e=>e.distance<.6))collision+=.25;
          if(focus){
            const rangeWeight=clamp((18-focus.distance)/8,.2,1),gunFraction=focus.barrels/Math.max(1,model.mounts.reduce((n,m)=>n+m.barrels,0));
            reward+=gunFraction*focus.quality*rangeWeight*.25*(t<=12?1.5:1)*(focus.urgent?3:1);
            fullSeconds+=full?.25:0;sideSeconds+=focus.opportunity?.25:0;
          }
        }
        rows.push({t,x:s.x,n:s.n,h:s.h,speed:s.speed,rudder:s.rudder,yaw:s.yaw,exposure,
          crossfire:inCrossfire,barrels:focus?.barrels||0,enemyAngle:focus?.enemyAngle??null,part:focus?.part||null});
        if(tick===horizon*4)break;
        let command=0;
        if(control.mode!=='hold'){
          const desired=control.mode==='track'?wrap(bearing(s,point(target,t+1))-control.relative):control.heading;
          const error=signed(desired-s.h),maxYaw=Math.max(.2,shared?shared.yawRateLimit(s.speed):deg(Math.abs(s.speed)*K/p.turning_radius_km));
          const wanted=clamp(error/3.5,-maxYaw,maxYaw);
          command=clamp(Math.round(2*(wanted+.65*(wanted-s.yaw))/maxYaw),-2,2);
          if(s.speed<0)command=-command;
        }
        if(t>=nextInput-1e-8){
          if(appliedGear!==control.gear)appliedGear+=Math.sign(control.gear-appliedGear);
          else if(appliedRudder!==command){appliedRudder+=Math.sign(command-appliedRudder);steeringChanges++;}
          nextInput=t+.5;
        }
        s=step(s,appliedGear,appliedRudder,.25);
      }
      return {target:target?.id||null,urgent:target?.urgent===true,control,rows,risk,peak,crossfire,collision,reward,fullSeconds,sideSeconds,firstRisk,firstFull,
        windows:intervals.filter(([a,b])=>b-a>=.5),steeringChanges,supported:collision===0&&crossfire===0&&risk<1e-8};
    }
    function plan(scene,horizon=60){
      const own=scene.ships[0],enemies=scene.ships.slice(1).filter(e=>e.active),start=enemies.map(e=>pose(own,e,0));
      const seed=[...start].sort((a,b)=>(b.urgent?100:0)+b.barrels*b.quality-((a.urgent?100:0)+a.barrels*a.quality))[0];
      const side=seed?Math.sign(signed(seed.bearing-own.h))||1:1;
      const targets=enemies.filter(e=>e.urgent||Math.sign(signed(bearing(own,e)-own.h))===side);
      const originalGear=initial(own).gear,gears=originalGear>0?[...new Set([originalGear,Math.max(1,originalGear-1),4])]:originalGear===0?[0,2,3,4]:[-1,1,2];
      let best=null,candidateCount=0;const urgentExists=enemies.some(e=>e.urgent);
      function rank(c){return [c.collision,c.supported?0:1,c.supported?0:c.crossfire,c.supported?0:c.risk,
        c.supported?(urgentExists&&!(c.urgent&&c.reward>0)?1:0):c.peak,
        c.supported?-c.reward:0,c.steeringChanges*.005+Math.abs(c.control.gear-originalGear)*.05];}
      function better(a,b){const aa=rank(a),bb=rank(b);for(let i=0;i<aa.length;i++){if(Math.abs(aa[i]-bb[i])>1e-9)return aa[i]<bb[i];}return false;}
      for(const target of targets.length?targets:[null])for(const gear of gears){
        const controls=[{mode:'hold',gear}];
        for(const change of [-60,-30,-15,-8,8,15,30,60])controls.push({mode:'heading',heading:wrap(own.h+change),gear});
        if(target)for(const angle of [35.5,38,40,45,55,70,110,140])controls.push({mode:'track',relative:angle*(Math.sign(signed(bearing(own,target)-own.h))||side),gear});
        for(const control of controls){const c=simulate(own,enemies,control,target,horizon);candidateCount++;if(!best||better(c,best))best=c;}
      }
      const baseline=simulate(own,enemies,{mode:'hold',gear:originalGear},enemies.find(e=>e.id===best.target),horizon);
      return {best,baseline,candidateCount,horizon,initial:start,preferredSide:side,canRecommendFire:best.supported&&best.reward>0,
        assumptions:['enemy constant heading and speed','own initial rudder and yaw zero','nominal propulsion and steering profile',
          'horizontal arcs and class/aspect heuristic, not penetration or expected damage','no turret readiness, islands, torpedoes or enemy reload observations'],
        gameInputs:0};
    }
    return {plan,simulate,pose,guns,step,initial,corridor,sharedMotion:!!shared,
      yawRateLimit:speed=>shared?shared.yawRateLimit(speed):Math.abs(deg(speed*K/p.turning_radius_km))};
  }
  root.WowsBoardPlanner={create};
  if(typeof module!=='undefined'&&module.exports)module.exports=root.WowsBoardPlanner;
})(globalThis);
