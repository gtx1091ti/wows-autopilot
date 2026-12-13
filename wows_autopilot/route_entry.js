'use strict';
// Evaluate entry postures at a strategic waypoint with the shared ship dynamics.
function evaluateEntry(planner,field,margins,entry,exit,own,applied,clock){
  const norm=Math.hypot(exit.x-entry.x,exit.n-entry.n);
  if(norm<.05)return [];
  const ux=(exit.x-entry.x)/norm,un=(exit.n-entry.n)/norm;
  const outHeading=Math.atan2(ux,un)*180/Math.PI;
  function trial(gear,lead){
    let s={...own};
    const controls={...applied};
    const poses=[];let crossing=null,turned=false,previousAlong=(s.x-entry.x)*ux+(s.n-entry.n)*un;
    for(let t=0;t<=150;t+=.5){
      const dx=s.x-entry.x,dn=s.n-entry.n,along=dx*ux+dn*un,lateral=Math.abs(dx*un-dn*ux);
      poses.push([s.x,s.n,s.h]);
      if(!crossing&&previousAlong<0&&along>=0){
        const headingError=Math.abs(((s.h-outHeading+540)%360)-180);
        const room=field.at(entry.x,entry.n)-margins.route_clearance_km;
        crossing={time:t,knots:s.speed,heading:s.h,heading_error:headingError,lateral_km:lateral,
          aligned:headingError<90&&lateral+.5641*Math.sin(headingError*Math.PI/180)<=room};
      }
      if(crossing&&along>=Math.min(norm,.5641))break;
      turned||=Math.hypot(dx,dn)<=lead;
      const h=turned?outHeading:Math.atan2(-dx,-dn)*180/Math.PI;
      s=planner.advance(s,controls,[],{mode:'heading',heading:h,gear},.5,planner.motion,clock+t);
      previousAlong=along;
    }
    const min=Math.min(...field.capsule(poses));
    return {gear,lead,crossing,minimum_km:min,feasible:!!crossing?.aligned&&min>=margins.envelope_tracking_km&&
      (s.x-entry.x)*ux+(s.n-entry.n)*un>=Math.min(norm,.5641)};
  }

  const trials=[];
  for(const gear of [1,2,3,4])for(const lead of [.15,.3,.6,1,1.5,2,3])trials.push(trial(gear,lead));
  return trials;
}
module.exports={evaluateEntry};
