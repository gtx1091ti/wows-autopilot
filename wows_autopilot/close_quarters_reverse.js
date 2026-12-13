'use strict';
const {steeringSafety,selectPlatformControl}=require('./platform_safety.js');

function reserve(branch,field){
  return Math.min(branch.map-(field ? .30 : .50),branch.minimumBoundary-.50,
    branch.ship===null?Infinity:branch.ship-.45,
    branch.torpedo===null?Infinity:branch.torpedo-.20);
}

function costToWaypoint(model,ctx,desired,goal){
  let state=ctx.initial,control={...ctx.current},pending=null;
  const sign=Math.sign(desired.telegraph);
  if(!sign)return Infinity;
  for(let tick=0;tick<=240;tick++){
    if(pending&&pending.tick===tick){control=pending.control;pending=null;}
    if(tick%2===0&&!pending){
      const axis=control.telegraph!==desired.telegraph?'telegraph':control.rudder!==desired.rudder?'rudder':null;
      if(axis)pending={tick:tick+8,control:{...control,[axis]:control[axis]+Math.sign(desired[axis]-control[axis])}};
    }
    if(control.telegraph===desired.telegraph&&sign*state.speed_knots>1){
      const dx=goal.x+ctx.width/2-state.x,dn=goal.n+ctx.height/2-state.north;
      const bearing=Math.atan2(dx,dn)*180/Math.PI;
      const heading=state.heading_deg+(sign<0?180:0);
      const turn=Math.abs(((bearing-heading)%360+540)%360-180)/2;
      const cruise=Math.abs(model.parameters.equilibrium_knots[control.telegraph+1]);
      return tick*.25+turn+Math.hypot(dx,dn)/(cruise*.0026854);
    }
    state=model.advance(state,control,.25);
  }
  return Infinity;
}

class CloseQuartersReverse{
  constructor(){this.since=null;this.entry=null;}
  reset(){this.since=null;this.entry=null;}
  select(model,ctx,order,now,speed,goal){
    const normal=selectPlatformControl(model,ctx,order);
    if(this.since===null&&(['clear','alternative_checked','single_curve'].includes(normal.state)||speed>9))return normal;
    const options=[],vetoes={};
    for(let gear=-1;gear<=4;gear++){
      for(let rudder=-2;rudder<=2;rudder++){
        if(ctx.jammed_axes.includes('telegraph')&&gear!==ctx.current.telegraph||
           ctx.jammed_axes.includes('rudder')&&rudder!==ctx.current.rudder)continue;
        const control={telegraph:gear,rudder};
        const proof=steeringSafety(model,ctx,control);
        if(!proof.allowed){
          if(gear>=0)for(const reason of new Set([...ctx.existingHazards,...proof.branches.flatMap(b=>b.hazards)]))
            vetoes[reason]=(vetoes[reason]||0)+1;
          continue;
        }
        options.push({control,margin:Math.min(...proof.branches.map(b=>reserve(b,!!ctx.terrainField))),
          cost:costToWaypoint(model,ctx,control,goal)});
      }
    }
    return this.choose(normal,options,vetoes,now,speed);
  }
  choose(normal,options,vetoes,now,speed){
    const forward=options.filter(o=>o.control.telegraph>=0),reverse=options.filter(o=>o.control.telegraph<0);
    reverse.sort((a,b)=>b.margin-a.margin||a.cost-b.cost);
    if(this.since===null){
      if(speed>9||forward.length||!reverse.length)return normal;
      this.since=now;this.entry={speed_kn:speed,vetoes};
    }
    const held=now-this.since;
    const forwardExit=forward.filter(o=>o.control.telegraph>0&&o.margin>=.05).sort((a,b)=>a.cost-b.cost)[0];
    const emergency=!reverse.length;
    const superior=forwardExit&&reverse.length&&forwardExit.cost<Math.min(...reverse.map(o=>o.cost));
    const audit={started:this.since,held_s:held,entry:this.entry,
      forward_margin_km:forwardExit?.margin??null,forward_time_s:forwardExit?.cost??null,
      reverse_time_s:reverse.length?Math.min(...reverse.map(o=>o.cost)):null};
    if(emergency||held>=10&&superior){
      this.reset();
      if(emergency)return {...normal,reverseEpisode:{...audit,exit:'all_reverse_vetoed'}};
      return {state:'alternative_checked',selected:forwardExit.control,reverseEpisode:{...audit,exit:'forward_margin_and_time'}};
    }
    return {state:'alternative_checked',selected:reverse[0].control,selectionReason:'close_quarters_reverse',reverseEpisode:audit};
  }
}
module.exports={CloseQuartersReverse,costToWaypoint};
