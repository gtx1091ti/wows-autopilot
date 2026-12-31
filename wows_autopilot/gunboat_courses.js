'use strict';
const {K,distance,bearing,wrap,signed}=require('./sustained_tactics');
const {standOff,fleetRisk,travel,firingWindow}=require('./gunboat_space');
const rad=Math.PI/180,step=.5;
const course=(heading,gear)=>({mode:'heading',target:null,side:1,heading:wrap(heading),gear});

// A change of helm due to a shell or torpedo is not a new route. Keep
// presenting the remaining segment for comparison on each replan. Even
// the incumbent has to pass the current map and threat checks again.
function advancePlan(plan,now){
  if(!plan||!Number.isFinite(now)||now<plan.clock)return null;
  const {clock,...base}=plan;
  if(!base.next)return base;
  const after=base.next.after-(now-clock);
  if(after<=step/2)return course(base.next.heading,base.next.gear);
  return {...base,next:{...base.next,after}};
}

function addTransitions(planner,obs,tracks,nav,env,arcs,prior,orders,forecast,horizon){
  if(prior?.next)orders.push(prior);
  const large=tracks.filter(tr=>tr.large&&tr.e.visible!==false);
  const ref=nav.nearby;
  if(!ref||!arcs.spans.length||!large.length)return;
  const own=obs.own;
  // Compare a direct turn, coasting through a turn and retaining the
  // trained broadside while reducing or reversing speed. No branch is
  // rejected just because its opening seconds show fewer guns.
  const clocks=large.map(tr=>firingWindow(tr,0)).filter(s=>s>0);
  const due=clocks.length?Math.min(...clocks):0;
  const spool=planner.model.motion.propulsion.spool_forward;
  const times=new Set([8,18]);
  if(due>spool+.5)times.add(Math.min(24,Math.round((due-spool)*2)/2));
  const drifting=obs.own.h+(obs.own.yaw||0)*env.response*.5;
  const start=[course(drifting,-1),course(drifting,0),course(drifting,4)];
  if(prior)start.push(course(prior.heading,prior.gear));
  for(const side of [-1,1]){
    start.push(course(own.h+side*156,4),course(own.h+side*156,2));
  }
  const seen=new Set();
  function add(first,after,heading,gear){
    heading=wrap(Math.round(heading*2)/2);
    if(gear===first.gear&&Math.abs(signed(first.heading-heading))<1)return;
    const id=[first.gear,first.heading,after,gear,heading].join('/');
    if(seen.has(id))return;
    seen.add(id);
    orders.push({...first,next:{after,heading,gear}});
  }
  for(const first of start){
    const path=forecast(planner,obs,first,Math.max(...times));
    for(const t of times){
      const p=path[Math.round(t*2)],b=bearing(p,ref.at(t+5));
      const outward=wrap(b+180);
      // Both sides are candidates. One may clear the ship that has not
      // fired while the other would turn across its line.
      for(const window of arcs.spans){
        const stern=b-window.side*window.kite;
        const bow=b-window.side*window.chase;
        const s=window.side;
        const current=signed(b-p.h);
        const preferred=Math.abs(signed(stern-p.h))<=Math.abs(signed(bow-p.h))?stern:bow;
        add(first,t,preferred,4);
        if(first.gear<=0||Math.sign(current)===s)add(first,t,stern,4);
        if(first.gear>0&&Math.sign(current)===s){
          // Finish the turn and stop, or reverse, so the same mounts
          // still bear without following an unnecessary full circle.
          add(first,t,preferred,0);
          add(first,t,preferred,-1);
        }
      }
      add(first,t,outward,4);
      if(first.gear<=0)add(first,t,b,4);
    }
  }
}

// A pose at the end of the scoring window can still be a trap. Test
// whether the hull can *actually* open enough reaction time if that
// formation continues, allowing travel through zero and a full turn.
// This tail only subtracts risk, so dominated candidates need no search.
function exitCost(planner,obs,tracks,env,api,plan,horizon){
  const large=tracks.filter(tr=>tr.large&&tr.e.visible!==false);
  if(!large.length)return {loss:0};
  const p=plan.path.at(-1);
  let critical=null,margin=Infinity,mx=0,mn=0;
  for(const tr of large){
    const e=tr.at(horizon);
    const d=Math.max(.05,distance(p,e));
    const arrival=travel(tr,d);
    // Exposure to a given enemy is governed by its actual flight, not
    // the fraction of our own gun range it happens to be at.
    const u=tr.at(horizon+24);
    const next=travel(tr,distance(p,u));
    const urgent=Math.min(arrival,next);
    if(urgent<margin){margin=urgent;critical=tr;}
    const w=1/Math.max(1,urgent*urgent);
    mx+=(p.x-e.x)/d*w;mn+=(p.n-e.n)/d*w;
  }
  if(!critical||margin>env.reaction+1.5)return {loss:0};
  const away=bearing(critical.at(horizon),p);
  const axis=wrap(Math.atan2(mx,mn)/rad);
  const headings=[away,axis,p.h];
  // The quicker turn can be on either side of a bow-on contact.
  if(Math.abs(signed(away-p.h))>140)headings.push(away-32,away+32);
  let best=null;
  const used=[];
  for(const heading of headings){
    if(used.some(h=>Math.abs(signed(h-heading))<3))continue;
    used.push(heading);
    const order=course(heading,4);
    const a={gear:p.gear,rudder:Math.round(p.rudder*2)};
    const future=[p];
    let ship=p,risk=0,worst=0,closest=Infinity,last=0,blocked=false,nextCheck=1;
    for(let i=1;i<=72;i++){
      const at=i*step;
      ship=planner.advance(ship,a,obs.enemies,order,step,planner.motion,obs.now+horizon+at-step,obs.prefix.rollout);
      future.push(ship);
      if(i>=nextCheck||i===72){
        const gap=api.clearance(ship);
        if(!(gap>=api.buffer)){blocked=true;break;}
        nextCheck=i+Math.min(5,Math.max(1,Math.floor((gap-api.buffer)/(env.top*K))));
      }
      if(i%12)continue;
      const q=fleetRisk(obs,tracks,ship,horizon+at,env);
      closest=Math.min(closest,q.nearest);
      const loss=q.urgency+.38*q.cross+.24*Math.max(0,q.mass-1)**2+q.contacts;
      worst=Math.max(worst,loss);risk+=loss/6;last=loss;
    }
    if(blocked)continue;
    // Prefer room that grows at the end. A little temporary compression
    // is acceptable if a vessel can out-run the surviving group.
    const guard=standOff(large,future,horizon,env);
    const loss=.7*risk+.35*worst+.35*last+guard.loss;
    if(!best||loss<best.loss)best={loss,heading,minKm:closest,blocked:guard.blocked};
    if(best.loss<1e-5)break;
  }
  // A shoreline can invalidate every fast exit. Its own rolling guard
  // remains authoritative even if no hypothetical exit survived.
  return best||{loss:.55,constrained:true};
}
module.exports={advancePlan,addTransitions,exitCost};
