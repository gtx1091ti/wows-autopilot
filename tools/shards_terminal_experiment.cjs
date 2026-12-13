'use strict';

// Predict motion to settled neutral for a destination with an explicit stop intent.
function nextControls(current,desired){
  const next={...current};
  for(const axis of ['telegraph','rudder']){
    if(next[axis]!==desired[axis]){
      next[axis]+=Math.sign(desired[axis]-next[axis]);
      break;
    }
  }
  return next;
}
function brakeOrder(state,elapsed,program){
  return {telegraph:program.gear===-1&&!program.reverseReleased&&state.speed_knots>1?-1:0,
    rudder:elapsed<program.hold&&Math.abs(state.speed_knots)>=1?program.rudder:0};
}
function predictStop(model,start,current,program,goal){
  let state=start,controls=current,reverseReleased=false;
  for(let elapsed=0;elapsed<100;elapsed++){
    if(state.speed_knots<=1)reverseReleased=true;
    controls=nextControls(controls,brakeOrder(state,elapsed,{...program,reverseReleased}));
    for(let i=0;i<4;i++)state=model.advance(state,controls,.25);
    if(controls.telegraph===0&&controls.rudder===0&&Math.abs(state.speed_knots)<.05&&
       Math.abs(state.rudder_fraction)<.025&&Math.abs(state.yaw_rate_deg_s)<.12){
      return {error:Math.hypot(state.x-goal.x,state.north-goal.n),seconds:elapsed+1};
    }
  }
  return null;
}
function selectStop(model,start,current,goal,tolerance){
  let best=null;
  for(const gear of [0,-1])for(const rudder of [0,-1,1,-2,2])for(const hold of rudder===0?[0]:[4,8,12,18]){
    const program={gear,rudder,hold},prediction=predictStop(model,start,current,program,goal);
    if(prediction&&prediction.error<=tolerance&&(!best||prediction.error<best.prediction.error)){
      best={...program,prediction};
    }
  }
  return best;
}
module.exports={nextControls,brakeOrder,selectStop};
