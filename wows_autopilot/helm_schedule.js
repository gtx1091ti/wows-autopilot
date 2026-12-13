'use strict';
// Observed axes have independent receipts. Special recovery programs can still
// request ordered future pulses, after the already-sent steps have settled.
function helmSchedule(ctx,target,ticks,delay,{serial=false,hold=false,passive=false,nextSingle=null}={}){
  let current={...ctx.current};
  const pending=new Map(),sent=new Set(),out=[];
  const receipts=ctx.pending_axes?.length?ctx.pending_axes:(ctx.pending_navigation?[ctx.pending_navigation]:[]);
  for(const r of receipts)pending.set(r.axis,{at:r.remaining_s,value:r.value});
  for(let i=0;i<ticks;i++){
    const t=i*.25;
    for(const [axis,p] of pending)if(t>=p.at-1e-9){current={...current,[axis]:p.value};pending.delete(axis);}
    if(i%2===0&&!passive){
      if(serial){
        if(!pending.size&&!(hold&&sent.size)){
          const step=nextSingle(current,target);
          for(const axis of ['telegraph','rudder'])if(step[axis]!==current[axis]){
            pending.set(axis,{at:t+delay,value:step[axis]});sent.add(axis);
          }
        }
      }else for(const axis of ['telegraph','rudder']){
        if(pending.has(axis)||current[axis]===target[axis]||(hold&&sent.has(axis)))continue;
        pending.set(axis,{at:t+delay,value:current[axis]+Math.sign(target[axis]-current[axis])});sent.add(axis);
      }
    }
    out.push(current);
  }
  return out;
}
module.exports={helmSchedule};
