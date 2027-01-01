'use strict';
// A gun solution answers "can I shoot this contact?". It cannot also
// authorize giving up water from which the next reload can be used.
const {bearing,distance,signed,wrap,axis,K,canBear,coverAngle,opensFiringLine,trackBank,readyMounts,crossingBearing,secondaryRangeOpportunity}=require('./sustained_tactics.js');
const {incomingLine,cruiser,CRUISER_REVIEW_KM}=require('./incoming_fire.js');
const {timeFactor,impactExposure}=require('./salvo_cycle.js');
const {returnAssessment,additionalPressure,prepareExchange,turnPass,protectedThrough,pauseFactor}=require('./exchange_clock.js');
const {firingWindows}=require('./arrival_defense.js');
const {interruptsManeuver,courseSegmentBlocked,clearForTurn,segmentConflict,unresolvedNearby}=require('./torpedo_course.js');
const {hullPairGap,hullBoundaryGap}=require('./platform_safety.js');
const {possibleBeam}=require('./last_seen_battleships.js');
const {firingPosition}=require('./firing_position.js');
const clamp=(v,a=0,b=1)=>Math.max(a,Math.min(b,v));
const rad=Math.PI/180,visible=e=>e.active&&e.visible!==false;
const FOCUS_SPREAD_DEG=28;
const big=e=>(e.kind||e.profile?.binding?.kind)==='Battleship'&&e.profile?.binding?.mainBatteryAvailable!==false;
// If the normal outward samples all hit a bank, the next available
// water can be between sample bearings. Look for an outer tangent
// before giving the opening to a position between two lanes.
function outerPass(own,anchor,index,line,router,model,obs){
  if(index!==0&&index!==line.lanes.length-1||!router?.field||!router.segment||!router.clearance||
     model.combatProfile?.solver!=='secondary_surface'||!obs?.secondaryRangeKnown||
     !obs.lineOfFire?.mainClear||!obs.lineOfFire.secondaryClear||line.seen?.size||line.sunk?.size||
     line.visited||line.cleared||obs.enemies?.some(e=>e.active)||obs.offlineTransitGoal||
     obs.terminalDestination||obs.terminalThreat||obs.grounded||own.obstructed||interruptsManeuver(obs))return null;
  const turn=model.motion.turning_radius_km,r=Math.min(obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm,obs.secondaryRangeKm);
  const length=distance(own,anchor),base=bearing(own,anchor),outward=index===0?-1:1;
  if(!(turn>0&&r>0&&length>.8*r&&length<2*r&&Number.isFinite(own.h)))return null;
  const margin=Math.max(router.manoeuvreKm||0,router.margin);
  const centre=line.lanes[index-outward];
  let best=null;
  for(const ratio of [.65,.60,.70,.55,.75]){
    const orbit=ratio*r,offset=Math.asin(orbit/length)/rad;
    for(const sign of [1,-1]){
      const heading=wrap(base+offset*sign),delta=signed(heading-own.h);
      if(Math.abs(delta)>65)continue;
      const dx=Math.sin(heading*rad),dn=Math.cos(heading*rad);
      if((dx*line.across.x+dn*line.across.n)*outward<=0||
         dx*line.forward.x+dn*line.forward.n<=0)continue;
      // Leave three radii before the nearest pass to shape the gun angle
      // or turn off again when the first real contacts appear.
      const km=Math.sqrt(length*length-orbit*orbit)-turn*3;
      if(km<turn*4)continue;
      const point={x:own.x+km*dx,n:own.n+km*dn};
      const beyond={x:point.x+dx*turn*2,n:point.n+dn*turn*2};
      const room=Math.min(router.clearance(point),router.clearance(beyond));
      const entryWidth=margin+turn*(1-Math.cos(delta*rad));
      if(room<turn+margin||line.index(point)!==index||line.index(beyond)!==index||
         !router.segment(own,beyond,entryWidth)||distance(point,anchor)>r||
         distance(point,centre)<=distance(point,anchor))continue;
      const lit=p=>router.clearance(p)>=router.margin&&distance(point,p)<=r&&
        obs.lineOfFire.secondaryClear(point,p)&&obs.lineOfFire.mainClear(point,p);
      if(!lit(anchor))continue;
      const lip={x:anchor.x+line.forward.x*turn*2,n:anchor.n+line.forward.n*turn*2};
      if(!lit(lip))continue;
      const score=2*Math.abs(ratio-.65)+.1*Math.abs(delta)/65-
         .12*clamp((room-margin)/(2*turn));
      if(!best||score<best.score)best={kind:'outer_pass',point,heading,side:Math.sign(signed(base-heading)),
        score,outward:true,lane:index,room,orbit};
    }
  }
  return best;
}

// Before contact the cap marks a sector, not a destination to drive through.
// Select the tangent from which a group arriving on that lane can be kept
// on one bank, with room to turn again. Adjacent caps are possible firing
// directions only. They never create a contact, target or fire permission.
function approachInnerLane(own,anchor,index,line,router,model,obs){
  const r=obs?.sustainedSecondaryRangeKm||obs?.secondaryRangeKm,turn=model.motion?.turning_radius_km;
  if(!router?.field||!router.segment||!router.clearance||!obs?.lineOfFire?.secondaryClear||!obs.lineOfFire.mainClear||
     model.combatProfile?.solver!=='secondary_surface'||!obs.secondaryRangeKnown||!(r>0&&turn>0)||
     !Number.isFinite(own.h)||index<=0||index>=line.lanes.length-1||line.seen?.size||line.sunk?.size||
     line.visited||line.cleared||obs.enemies?.some(e=>e.active)||obs.terminalDestination||
     obs.offlineTransitGoal||obs.terminalThreat||obs.grounded||own.obstructed||interruptsManeuver(obs))return null;
  const d=distance(own,anchor),ahead=(anchor.x-own.x)*line.forward.x+(anchor.n-own.n)*line.forward.n;
  if(ahead<r*.8||ahead<d*.65)return null;
  const entry=bearing(own,anchor),bestRadius=Math.min(r*.68,d*.72);
  const margin=Math.max(router.margin,router.manoeuvreKm||0);
  const choices=[];
  for(const side of [-1,1])for(const scale of [1,.86,1.12,.72]){
    const orbit=bestRadius*scale;
    const bias=Math.asin(orbit/d)/rad;
    const heading=wrap(entry-side*bias),delta=Math.abs(signed(heading-own.h));
    const length=Math.sqrt(d*d-orbit*orbit)-turn*1.5;
    if(delta>65||length<turn*4)continue;
    const ray=k=>({x:own.x+k*Math.sin(heading*rad),n:own.n+k*Math.cos(heading*rad)});
    const point=ray(length);
    if(line.index(point)!==index||router.clearance(point)<turn+margin||
       !router.segment(own,point,margin)||!router.segment(point,ray(length+turn*1.5),margin))continue;
    // The route must support both weapons on at least one water sample in
    // the sector. A target at the exact cap centre may be on a small island.
    let openings=0;
    for(const offset of [0,-turn*1.5,turn*1.5]){
      const aim={x:anchor.x+line.forward.x*offset,n:anchor.n+line.forward.n*offset};
      if(router.clearance(aim)<router.margin||distance(point,aim)>r||
         !obs.lineOfFire.secondaryClear(point,aim)||!obs.lineOfFire.mainClear(point,aim))continue;
      openings++;
    }
    if(!openings)continue;
    // The incoming group approaches from the far lip of the cap. Check
    // that the ship can actually engage there, not just a bare cap centre
    // on this side of a headland.
    const contact={x:anchor.x+line.forward.x*turn*4,n:anchor.n+line.forward.n*turn*4};
    if(router.clearance(contact)<router.margin||distance(point,contact)>r||
       !obs.lineOfFire.secondaryClear(point,contact)||!obs.lineOfFire.mainClear(point,contact))continue;
    let shielding=0;
    for(const other of [line.lanes[index-1],line.lanes[index+1]]){
      if(router.clearance(other)<router.margin)continue;
      shielding+=clamp((distance(point,other)-r)/(r*.45));
      if(!obs.lineOfFire.secondaryClear(point,other))shielding+=.5;
    }
    const room=Math.min(router.clearance(point),router.clearance(ray(length+turn*1.5)));
    if(room<turn*1.5+margin)continue;
    const cost=2*Math.abs(scale-1)+.2*delta/65+.3*(3-openings)-
      .4*clamp((room-margin)/(3*turn))-.15*shielding;
    choices.push({point,side,heading,score:cost,lane:index,kind:'inner_flank',orbit,room,openings});
  }
  const tangent=choices.sort((a,b)=>a.score-b.score)[0];
  if(tangent){
    // Do not cross a clear home axis just to reach a tangent on the
    // opposite bank. Look for a firing station on the spawn side first.
    const lateral=line.offset(own)-line.offset(anchor);
    if(line.home&&Math.abs(lateral)>turn*2&&
       lateral*(line.offset(tangent.point)-line.offset(anchor))<0){
      const same=contactStation(own,anchor,index,line,router,r,turn,obs.lineOfFire,0,Math.sign(lateral));
      if(same)return same;
    }
    return tangent;
  }
  const covered=coveredEntry(own,anchor,index,line,router,r,turn,obs.lineOfFire,
    cruiser(obs)?CRUISER_REVIEW_KM:Math.max(r,14));
  const station=covered||contactStation(own,anchor,index,line,router,r,turn,obs.lineOfFire);
  return stagingFlank(own,anchor,index,line,router,r,turn,obs,station)||station;
}

// If the middle lane has no useful tangent, a navigable centreline can
// still lead straight into a closing front. Sample the advancing water
// on all three public lanes. Favour an oblique approach with guns on one
// wing, screened from the other, and room to continue through the turn.
// The sampling points never enter the target roster or bind a later leg.
function stagingFlank(own,anchor,index,line,router,r,turn,obs,station){
  const f=line.forward,a=line.across,edge=Math.max(router.margin,router.manoeuvreKm||0);
  if(!router.field?.capsule||!obs.allies?.length||!obs.lineOfFire.arc||
     station&&station.kind!=='covered_entry'||!a)return null;
  const move=(p,h,d)=>({x:p.x+d*Math.sin(h*rad),n:p.n+d*Math.cos(h*rad)});
  const roomAt=(p,h)=>Math.min(router.clearance(p),router.clearance(move(p,h,2*turn)));
  const hasRoom=station&&(roomAt(station.point,station.heading)>turn+edge||
     Math.abs(line.offset(station.point)-line.offset(own))>=3*turn);
  const fire=obs.lineOfFire,water=[],length=Math.min(.8*r,distance(own,anchor)-2*turn);
  if(length<turn*5)return null;
  for(const side of [-1,0,1]){
    const lane=line.lanes[index+side];
    for(const offset of [-2*turn,0,2*turn])for(const z of [-.2,0,.22,.45]){
      const p={x:lane.x+a.x*offset+f.x*r*z,n:lane.n+a.n*offset+f.n*r*z};
      if(router.clearance(p)>edge)water.push({p,side});
    }
  }
  const flank=side=>obs.allies.some(e=>e.active!==false&&
    side*(line.offset(e)-line.offset(own))>3*turn);
  // The side labels alone cannot tell whether the middle column and the
  // near wing would pin the ship together. At each stage, count pairs of
  // open approaches which cannot share either end of the hull. This is a
  // geometrical comparison between stations, not a count of unseen ships.
  const review=Math.max(r,cruiser(obs)?CRUISER_REVIEW_KM:14);
  const survey=(p,h)=>{
    let crossings=0,battery=0,pressing=0;
    for(const at of [p,move(p,h,2*turn)]){
      const bank=[];
      for(const {p:aim,side}of water){
        const d=distance(aim,at);
        if(d>review)continue;
        const b=bearing(at,aim);
        if(d<=r&&axis(b-h)>=20&&fire.mainClear(at,aim)&&fire.secondaryClear(at,aim))battery++;
        if(!fire.mainClear(aim,at))continue;
        if(d<r*.6)pressing++;
        const cover=coverAngle(obs,d,32);
        for(const q of bank)if(side!==q.side&&Math.min(q.d,d)<=r&&axis(b-q.b)>cover+q.cover)crossings++;
        bank.push({b,d,cover,side});
      }
    }
    return {crossings,battery,pressing};
  };
  const baseline=hasRoom?survey(station.point,station.heading):null;
  if(baseline&&!baseline.crossings)return null;
  let best=null;
  for(const side of [-1,1]){
    if(!flank(side))continue;
    const lane=line.lanes[index+side];
    for(const angle of [35,45,55]){
      const h=wrap(Math.atan2(f.x,f.n)/rad+side*angle*Math.sign(f.n*a.x-f.x*a.n));
      if(Math.abs(signed(h-own.h))>65)continue;
      const point=move(own,h,length),ahead=move(point,h,2*turn);
      const room=roomAt(point,h);
      if(room<turn+router.margin||!router.segment(own,ahead,edge)||
         side*(line.offset(lane)-line.offset(point))< -turn)continue;
      // Do not cut across a parallel attacker or block its spawn exit.
      if(obs.allies.some(e=>e.active!==false&&side*(line.offset(e)-line.offset(own))>0&&
         side*(line.offset(e)-line.offset(point))<2*turn&&
         Math.abs((e.x-own.x)*f.x+(e.n-own.n)*f.n)<length))continue;
      const exits=[-55,55].filter(d=>router.segment(point,move(point,h+d,4*turn),edge)).length;
      if(!exits)continue;
      let flankGuns=0,centre=0,exposed=0,near=0;
      for(const at of [point,ahead])for(const q of water){
        // The ship can already turn at the station. The straight
        // continuation is a second opportunity, not a forced passage.
        const d=distance(at,q.p),weight=at===point?1:.5;
        if(q.side===-side){
          if(d<=Math.max(r,cruiser(obs)?CRUISER_REVIEW_KM:14)&&fire.mainClear(q.p,at))exposed+=weight;
          continue;
        }
        if(d>r||!fire.mainClear(at,q.p)||!fire.secondaryClear(at,q.p))continue;
        if(d<4*turn)near++;
        const guns=weight*(axis(bearing(at,q.p)-h)>=20?1:.25);
        if(q.side)flankGuns+=guns;else centre+=guns;
      }
      if(near)continue;
      let comparison=null;
      if(baseline){
        const trial=survey(point,h);
        // Losing one possible battery position must remove more than a
        // proportionate share of crossfire. Keep two of three sampled
        // firing opportunities (rounded down on the finite lattice),
        // and do not compete just by hiding behind an island.
        if(trial.battery<Math.max(2,Math.floor(2*baseline.battery/3))||
           trial.crossings>=baseline.crossings||
           trial.pressing>Math.max(baseline.pressing,3)||
           trial.crossings*baseline.battery>=baseline.crossings*trial.battery)continue;
        comparison={baseline,trial};
      }else if(flankGuns<2)continue;
      // A second firing sector is a liability when it can catch a turn
      // through the first. Compare protected opportunities, not the
      // absolute number of ships visible from a broadside.
      const score=comparison?comparison.trial.battery/(1+comparison.trial.crossings):
        (flankGuns+.5*centre)/(1+exposed);
      if(!best||score>best.score||score===best.score&&
         (exits>best.exits||exits===best.exits&&room>best.room)){
        best={kind:'staging_flank',lane:index,point,heading:h,score,room,
          side:Math.sign(signed(bearing(point,anchor)-h)),flankGuns,centre,exposed,exits,
          ...(comparison?{comparison}:{})};
      }
    }
  }
  return best;
}

// A clear route to the centre says nothing about our ability to leave it.
// Look for a cross-lane firing station with a forward continuation. The
// public lane is a sampling axis only; no invented target enters the roster.
function contactStation(own,anchor,index,line,router,r,turn,fire,flank=0,preferred=0){
  if(!router?.field?.capsule||!router.segment||!router.clearance||!(r>0&&turn>0)||
     !fire?.secondaryClear||!fire.mainClear||index<=0||index>=line.lanes.length-1)return null;
  const edge=Math.max(router.margin,router.manoeuvreKm||0);
  const point=(along,side)=>({x:anchor.x+line.forward.x*along+line.across.x*side,
    n:anchor.n+line.forward.n*along+line.across.n*side});
  const lateral=line.offset(own)-line.offset(anchor);
  const advance=(anchor.x-own.x)*line.forward.x+(anchor.n-own.n)*line.forward.n;
  if(advance<turn*2)return null;
  // A straight water lane can already be screened by an island chain.
  // Compare the same side approaches from both stations before paying
  // for a detour. These public water samples never become combat tracks.
  const middle=point(-r*.52,0);
  const direct=!flank&&!preferred&&router.segment(own,middle,edge)&&router.segment(middle,anchor,edge)&&
    router.clearance(middle)>turn+edge&&fire.mainClear(middle,anchor)&&fire.secondaryClear(middle,anchor);
  const neighbours=[];
  if(direct)for(const lane of [line.lanes[index-1],line.lanes[index+1]]){
    const step=line.offset(lane)-line.offset(anchor);
    for(const scale of [.45,.68,.9]){
      const q=point(2*turn,step*scale);
      if(router.clearance(q)>edge)neighbours.push(q);
    }
  }
  const lanesInSight=p=>neighbours.reduce((n,q)=>n+Number(fire.secondaryClear(p,q)&&fire.mainClear(p,q)),0);
  const middleLines=lanesInSight(middle);
  let best=null;
  for(const sign of flank?[flank]:[-1,1]){
    if(preferred&&preferred!==sign)continue;
    const near=line.lanes[index+sign],far=line.lanes[index-sign];
    const separation=Math.abs(line.offset(near)-line.offset(anchor));
    const width=Math.min(r*(flank?1:.85),separation*(flank?.99:.88));
    for(const ratio of [1,.86,.78,.70,.62,.54,.46,.38])for(const depth of [.68,.60,.52,.44,.36,.28,.20,.12,.04]){
      const lateralKm=width*ratio;
      if(flank&&(lateralKm<Math.max(.32*r,Math.abs(lateral)-turn)||depth*r>advance-turn*1.3))continue;
      const p=point(-depth*r,sign*lateralKm);
      const heading=bearing(own,p),delta=Math.abs(signed(heading-own.h));
      if(delta>(flank?58:63)||distance(own,p)<turn*(flank?4:2.3))continue;
      const exit={x:p.x+turn*2.2*Math.sin(heading*rad),n:p.n+turn*2.2*Math.cos(heading*rad)};
      const room=Math.min(router.clearance(p),router.clearance(exit));
      if(room<turn+edge||!router.segment(own,p,edge)||!router.segment(p,exit,edge))continue;
      const sight=aim=>router.clearance(aim)>=router.margin&&distance(p,aim)<r&&
        fire.secondaryClear(p,aim)&&fire.mainClear(p,aim);
      const centreAt=flank?sign*Math.min(.34*r,.35*separation):0;
      const front=[-1,0,1].map(i=>point(3*turn,centreAt+i*2*turn)).filter(sight).length;
      const centre=[-1,0,1].map(i=>point(0,centreAt+i*2*turn)).filter(sight).length;
      if(!front||!centre)continue;
      const angle=signed(bearing(p,point(0,centreAt))-heading);
      if(Math.abs(angle)<25||Math.abs(angle)>150)continue;
      if(neighbours.length&&lanesInSight(p)>=middleLines)continue;
      const mask=distance(p,far)>r||!fire.secondaryClear(p,far);
      // Leave depth in front of the ship to see the first wave. Two
      // independent approaches into the lane are preferable to a slit.
      const cost=.32*delta/60+.30*Math.abs(Math.abs(angle)-60)/60+
        .24*Math.abs(.7-ratio)+.35*Number(!mask)+.18*Number(sign*lateral<-turn)+
        .55*Math.max(0,.48-depth)+.15*Number(front<2)+.35*Number(preferred&&lateralKm<turn*5)-
        .06*(front+centre)-.35*clamp((room-edge)/(turn*3));
      if(!best||cost<best.score)best={kind:'contact_station',point:p,side:Math.sign(angle),
        heading,score:cost,lane:index,room,openings:centre,front,orbit:lateralKm};
    }
  }
  return best;
}

// Before there are targets, sample navigable water on the public approach
// axes. Compare several positions through the entrance, not the visibility
// of one cap at one point. These samples must never enter the ship roster.
function entryScreen(v,water,turn,r,review,fire,router){
  const total={main:0,secondary:0,overlap:0,open:0,near:0};
  for(const step of [-2,-1,0,1,1.5]){
    const ship={x:v.point.x+turn*step*Math.sin(v.heading*rad),
      n:v.point.n+turn*step*Math.cos(v.heading*rad)};
    if(router.clearance(ship)<router.margin)return null;
    let left=0,right=0;
    for(const {p,side} of water){
      const d=distance(ship,p);
      if(!side){
        if(d>r)continue;
        if(fire.mainClear(ship,p))total.main++;
        if(axis(bearing(ship,p)-v.heading)>=20&&fire.secondaryClear(ship,p))total.secondary++;
      }else if(d<=review&&fire.mainClear(p,ship)){
        // No identified shooter yet. Reciprocal main arcs are a proxy for
        // potential exposure, not clearance to fire or a known enemy count.
        total.open++;
        if(d<=r)total.near++;
        if(side<0)left++;else right++;
      }
    }
    total.overlap+=Math.min(left,right);
  }
  return total;
}

function screenedEntry(candidates,water,turn,r,review,fire,router){
  const first=candidates[0];
  if(!first?.direct||candidates.length<2)return null;
  const inspect=v=>entryScreen(v,water,turn,r,review,fire,router);
  const ref=inspect(first);
  if(!ref?.overlap||!ref.near||!ref.secondary||!ref.main)return null;
  let best=null;
  for(const v of candidates.slice(1)){
    if(!v.direct||v.front<first.front||v.openings<first.openings-1)continue;
    const trial=inspect(v);
    if(!trial||!trial.main||!trial.secondary||trial.open>=ref.open||trial.near>=ref.near||
       trial.overlap>=ref.overlap)continue;
    // Preserve both kinds of firing opportunity. Demand a reduction in
    // both close and intersecting directions greater than the access lost.
    const retained=Math.min(1,trial.main/ref.main,trial.secondary/ref.secondary);
    const gain=retained-Math.max(trial.near/ref.near,trial.overlap/ref.overlap);
    if(retained<2/3||gain<=0||best&&best.screen.gain>=gain)continue;
    best={...v,screen:{basis:'public_approach_water',reference:ref,trial,gain}};
  }
  return best;
}

// With an island across the public lane axis there need not be a
// tangent. Compare staging water on the near side of the opening. Check
// the lateral approaches as well as the centre (often a land pixel).
function coveredEntry(own,anchor,index,line,router,r,turn,fire,review){
  const f=line.forward,a=line.across,edge=Math.max(router.margin,router.manoeuvreKm||0);
  const pointAt=(depth,across)=>({x:anchor.x+depth*f.x+across*a.x,n:anchor.n+depth*f.n+across*a.n});
  if(router.segment(pointAt(-r*.75,0),anchor,edge))return null;
  const choices=[];
  for(const dir of [-1,1]){
    const nearSide=line.lanes[index+dir],farSide=line.lanes[index-dir];
    const extent=Math.min(r*.5,Math.abs(line.offset(nearSide)-line.offset(anchor))/2-edge);
    if(!(extent>turn*2))continue;
    const aimOffset=Math.min(extent*.5,turn*3);
    for(const w of [1,.75,.5])for(const d of [.45,.36,.54]){
      const point=pointAt(-d*r,dir*extent*w),room=router.clearance(point);
      if(line.index(point)!==index||room<turn+edge||distance(own,point)<turn*4)continue;
      const heading=bearing(own,point),rel=signed(bearing(point,anchor)-heading);
      if(Math.abs(signed(heading-own.h))>62)continue;
      const direct=router.segment(own,point,edge);
      if(direct&&(Math.abs(rel)<26||Math.abs(rel)>108))continue;
      // The contour continues through at least one turning radius in the
      // direction of travel. An apparent firing point in a cul-de-sac fails.
      const exit={x:point.x+Math.sin(heading*rad)*turn*1.5,n:point.n+Math.cos(heading*rad)*turn*1.5};
      if(direct&&!router.segment(point,exit,edge))continue;
      const row=depth=>{
        let n=0;
        for(const offset of [-aimOffset,-.5*aimOffset,0,.5*aimOffset,aimOffset]){
          const p=pointAt(depth,offset);
          if(router.clearance(p)>=router.margin&&distance(point,p)<r&&
             fire.secondaryClear(point,p)&&fire.mainClear(point,p))n++;
        }
        return n;
      };
      const front=row(turn*3),middle=row(0);
      if(!front||!middle||front+middle<4)continue;
      // No assumed enemy coordinates. A masked, distant adjacent lane is
      // a useful shield only when the local lane is still accessible.
      const isolation=distance(point,farSide)>r||!fire.secondaryClear(point,farSide);
      const score=Math.abs(Math.abs(rel)-65)/100+.14*(!direct)+.32*(!isolation)-
        .32*w-.15*clamp((room-edge)/(turn*2))-.036*(middle+front);
      choices.push({point,side:Math.sign(rel),heading:wrap(heading),score,lane:index,
        kind:'covered_entry',room,openings:middle,front,direct});
    }
  }
  // Limit graph work at spawn. The normal route and swept controller
  // still verify the chosen leg before it reaches the helm.
  choices.sort((p,q)=>p.score-q.score);
  if(choices.length>1&&choices[0].direct){
    const water=[];
    for(const side of [-1,1]){
      const spacing=line.offset(line.lanes[index+side])-line.offset(anchor);
      for(const ratio of [.15,.42,.65,.88])for(const step of [1.5,3.5,5.5]){
        const p=pointAt(step*turn,spacing*ratio);
        if(router.clearance(p)>router.margin)water.push({p,side:ratio===.15?0:side});
      }
    }
    const screened=screenedEntry(choices,water,turn,r,review,fire,router);
    if(screened)return screened;
  }
  for(const v of choices.slice(0,3)){
    if(v.direct)return v;
    const path=router.route?.(own,v.point);
    if(!path?.reachable||path.clearanceRecovery||path.projectedDestination||!path.points.length||path.points.length>2)continue;
    const p=path.points[0];
    if(Math.abs(signed(bearing(own,p)-own.h))>65)continue;
    const heading=path.points.length===1?bearing(own,v.point):bearing(p,v.point);
    if(Math.abs(signed(heading-bearing(own,p)))>70)continue;
    const rel=signed(bearing(v.point,anchor)-heading);
    if(Math.abs(rel)<26||Math.abs(rel)>108)continue;
    const exit={x:v.point.x+Math.sin(heading*rad)*turn*1.5,n:v.point.n+Math.cos(heading*rad)*turn*1.5};
    if(!router.segment(v.point,exit,edge))continue;
    return {...v,heading:wrap(heading),side:Math.sign(rel)};
  }
  return null;
}

function travel(p,t){
  const m=p.motionEstimate;
  if(m?.speedIsMeasured&&Number.isFinite(m.eastKmPerSecond)&&Number.isFinite(m.northKmPerSecond))
    return {x:p.x+t*m.eastKmPerSecond,n:p.n+t*m.northKmPerSecond};
  const h=((p.h||0)-(p.courseSlip||0))*rad,d=K*(p.speed||0)*t;
  return {x:p.x+d*Math.sin(h),n:p.n+d*Math.cos(h)};
}
const headingOf=(own,c,e)=>c.mode==='track'&&e?wrap(bearing(own,e)-c.side*c.angle):c.heading;
// A mobility nudge is useful if it restores fire. It must not undo a
// powered, already productive approach to several closing batteries.
// 'base' is the director's checked 16 s rollout of the actual order.
function pacedApproach(obs,window,target,base){
  if(obs.combatProfile?.solver!=='secondary_surface'||!window?.front||
     window.target!==target.id||!(window.rivals?.length>=2)||!(window.pacedClosure>0)||
     !obs.secondaryRangeKnown||!obs.lineOfFire?.secondaryClear||interruptsManeuver(obs))return null;
  const c=base.combo,ship=base.terminalShip,r=window.sustainedSecondaryRangeKm;
  if(!ship||!(r>0&&c.gear>=2&&c.gear<4&&c.gear>=window.match&&ship.speed>=window.cruise*.42)||
     base.collision||base.torpedoRisk||base.nearTorpedo||base.flightExposure||base.maxDualRun||
     base.freedom==='pinned'||base.freedom==='dead_end'||base.newTerrainCollision||base.minClear<.6)return null;
  const seconds=16,foe={...target,...travel(target,seconds)};
  if(distance(obs.own,target)>r||distance(ship,foe)>r||!obs.lineOfFire.secondaryClear(obs.own,target)||
     !obs.lineOfFire.secondaryClear(ship,foe))return null;
  const closing=[],azimuths=[];
  let split=false;
  for(const e of obs.enemies){
    if(!visible(e)||!big(e)||!window.rivals.includes(e.id)||e.incomingBlocked||
       (e.fireCycle?.guardIn||0)>seconds||distance(obs.own,e)>e.profile?.range)continue;
    const point=travel(e,seconds),d=distance(ship,point);
    // Include closure during the next measured helm/propulsion response.
    const gain=distance(obs.own,e)-d;
    if(!(gain>0&&d-gain*window.restore/seconds<=r&&incomingLine(obs,e,ship,point)))continue;
    const az=bearing(ship,point);
    if(azimuths.some(h=>axis(h-az)>FOCUS_SPREAD_DEG))split=true;
    azimuths.push(az);closing.push(e.id);
  }
  return split?{reason:'keep_moving_inside_secondary_range',originalGear:c.gear,
    closing,projectedRangeKm:distance(ship,foe),terminalSpeedKn:ship.speed}:null;
}

// A shot launched on the open side of a ridge can arrive after the
// shooter has disappeared. Score the receiving hull, not its firing target.
// The director provides 16 seconds of poses in half-second steps.
function arrivalArc(obs,batteries,arc,hull,restoreSeconds=0){
  if(obs.combatProfile?.solver!=='secondary_surface'||!arc?.incoming||
     !obs.incomingReview?.checks||!obs.secondaryRangeKnown||!obs.executionFeedback?.mainShot||
     !obs.bank?.some(b=>b.available!==false)||interruptsManeuver(obs))return null;
  const salvos=obs.impacts?.size?[...obs.impacts].filter(([i])=>i>0&&i<=32):[];
  // A ready but masked / still traversing mount cannot erase an actual
  // arrival. Only speculative launches need an entirely free reload window.
  const lead=Math.max(8,restoreSeconds);
  if(obs.bank.some(b=>b.available!==false&&!Number.isFinite(b.readyAt)))return null;
  const partial=obs.bank.some(b=>b.available!==false&&b.readyAt-obs.now<=lead);
  if(partial&&!salvos.length)return null;
  const rows=[];
  for(const e of partial?[]:batteries){
    const shot=obs.incomingReview.checks.find(o=>o.id===e.id);
    if(!shot?.clear||!shot.reachable||!(shot.flight>0)||shot.km>obs.secondaryRangeKm+1)continue;
    rows.push({e,travelTime:shot.flight,az:bearing(obs.own,e)});
  }
  const split=rows.some(a=>rows.some(b=>axis(a.az-b.az)>FOCUS_SPREAD_DEG));
  if(!salvos.length&&!split)return null;
  // Precompute launch positions once for every steering alternative.
  // No discharge record means we cannot assume a protected interval.
  const releases=[];
  for(const {e,travelTime} of rows){
    const first=Math.max(0,e.fireCycle?.guardIn||0);
    for(let t=first;t+travelTime<16.25;t++){
      const source={...e,...travel(e,t)};
      releases.push({source,step:Math.round((t+travelTime)*2)});
    }
  }
  if(!salvos.length&&!releases.length)return null;
  return positions=>{
    let peak=0;
    for(const [i,salvo] of salvos){
      const p=positions[i];
      if(!p)continue;
      const ship={x:p[0],n:p[1],h:p[2]};
      for(const shell of salvo){
        const angle=axis(Math.atan2(shell.ux,shell.un)/rad-ship.h);
        if(angle>peak)peak=Math.max(peak,angle*impactExposure([shell],ship,hull));
      }
    }
    for(const {source,step} of releases){
      const p=positions[step];
      if(!p)continue;
      const end={x:p[0],n:p[1]};
      const angle=axis(bearing(end,source)-p[2]);
      if(angle>peak&&arc.incoming(source,end,null,true)?.clear!==false)peak=angle;
    }
    return peak;
  };
}

// Earliest *usable* firing opportunity on a moving hull. A loaded rear
// mount out of arc does not determine the opening time. Never advance the
// real gun bank or issue a weapon command during this comparison.
function batteryWindow(obs,model,target,poses){
  if(!poses?.length||!target||!obs.bank?.length||obs.bank.length!==model.mounts?.length||
     !obs.lineOfFire?.mainClear||!Number.isFinite(obs.now)||
     obs.bank.some(v=>v.available!==false&&(!Number.isFinite(v.readyAt)||!Number.isFinite(v.yaw))))return null;
  const bank=obs.bank.map(g=>({...g}));
  const opportunities=[];
  let first=null,count=0,best=0,at=null,previous;
  for(let i=0;i<poses.length;i++){
    const [x,n,h]=poses[i],own={x,n,h},t=i*.5;
    const foe={...target,...travel(target,t)},d=distance(own,foe);
    const flight=obs.lineOfFire.flightSeconds?.(d)??0;
    const rel=crossingBearing(own,foe,flight);
    // The bank spent this half-second following the previous bearing.
    // Training against the endpoint first grants free yaw on a hard turn.
    if(i)trackBank(model,bank,previous,rel,.5);
    previous=rel;
    const ready=readyMounts(model,bank,rel,obs.now+t);
    if(!ready.length||d>obs.mainRangeKm)continue;
    const guns=ready.reduce((v,k)=>v+(model.mounts[k].barrels||1),0);
    if(guns<=best)continue;
    const end=travel(foe,flight);
    if(!obs.lineOfFire.mainClear(own,end))continue;
    if(first===null){first=t;count=guns;}
    best=guns;at=t;
    opportunities.push({t,guns});
  }
  return {first,count,best,at,opportunities};
}
// A supplementary early mount must not erase the larger opportunity
// which is still present at the original deadline. These windows
// compare attainable barrels. They never authorize firing.
function retainsWindow(before,after){
  if(!before||before.first===null)return true;
  if(!after||after.first===null||after.first>before.first+.5||after.best<before.best)return false;
  if(after.count<before.count&&!after.opportunities?.some(p=>
    p.t>after.first&&p.t<=before.first+.5&&p.guns>=before.count))return false;
  const reaches=(n,t)=>after.count>=n&&after.first<=t+.5||
    after.best>=n&&after.at<=t+.5||!!after.opportunities?.some(p=>p.guns>=n&&p.t<=t+.5);
  return reaches(before.count,before.first)&&reaches(before.best,before.at);
}

// During an independently verified recovery, protect the actual
// upcoming salvo. A separate later group cannot turn the ship back
// just to preserve the maximum number observed in a 16-second sweep.
function nextSalvo(before,after,recovery){
  if(!recovery||!before?.opportunities?.length||before.first===null)return retainsWindow(before,after);
  const first=before.opportunities.filter(p=>p.t<=before.first+2).at(-1);
  if(!first||first.guns>=before.best)return retainsWindow(before,after);
  return retainsWindow({...before,best:first.guns,at:first.t},after);
}

// A covered staging point may be reachable from spawn while its straight
// continuation funnels the hull into the middle of two island chains.
// Before the first contact, look for a *second* navigable leg on the same
// shoulder. Cap geometry supplies water samples, never an enemy or a lock.
function coveredContinuation(obs,director,router,leg){
  const {line,model,planner}=director;
  if(!['covered_entry','inner_flank','contact_station'].includes(leg?.kind)||leg.completed||!line||leg.lane!==line.current||
     !router?.field?.capsule||!planner?.advance||!router.segment||!router.clearance||
     model?.combatProfile?.solver!=='secondary_surface'||line.seen?.size||line.sunk?.size||
     line.cleared||line.visited||obs.enemies.some(e=>e.active)||obs.terminalDestination||
     obs.terminalThreat||obs.offlineTransitGoal||obs.grounded||obs.own.obstructed||
     interruptsManeuver(obs)||!obs.secondaryRangeKnown||!obs.lineOfFire?.secondaryClear||
     !obs.lineOfFire.mainClear||obs.executionFeedback?.collision||director.clearanceRecovery)return null;
  const own=obs.own,anchor=line.lanes[line.current],f=line.forward,a=line.across;
  const dir=Math.sign(line.offset(leg.point)-line.offset(anchor)),outer=line.lanes[line.current+dir];
  const r=model.motion.turning_radius_km,top=model.motion.propulsion.max_forward;
  const range=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||Infinity);
  const depth=(anchor.x-own.x)*f.x+(anchor.n-own.n)*f.n;
  if(!outer||!dir||!(r>0&&top>0&&range>0&&depth>5*r&&depth<range))return null;
  if(leg.kind==='inner_flank'||leg.kind==='contact_station'){
    // Reaching the first tangent does not imply that the centre has
    // become a good route. Recheck the same flank from the moving hull.
    const station=contactStation(own,anchor,line.current,line,router,range,r,obs.lineOfFire,dir);
    if(!station)return null;
    const order={mode:'heading',heading:station.heading,gear:4};
    const legClear=delay=>{
      const applied={...obs.applied,navigationWait:Math.max(delay,obs.applied.navigationWait||0)};
      let q=own;const poses=[[q.x,q.n,q.h]];
      for(let j=0;j<32;j++){
        q=planner.advance(q,applied,[],order,.5,planner.motion,obs.now+.5*j);
        poses.push([q.x,q.n,q.h]);
      }
      return Math.min(...router.field.capsule(poses));
    };
    const gap=legClear(0),late=legClear(.5),edge=Math.max(router.margin,router.manoeuvreKm||0);
    return gap>=edge&&late>=edge?
      {...station,kind:'flank_follow',clearanceKm:gap,delayedClearanceKm:late}:null;
  }
  const at=(along,lateral)=>({x:anchor.x+f.x*along+a.x*lateral*dir,n:anchor.n+f.n*along+a.n*lateral*dir});
  const edge=Math.max(router.margin,router.manoeuvreKm||0);
  const extent=Math.min(range*.6,Math.abs(line.offset(outer)-line.offset(anchor))*.5-edge);
  const minWidth=r+edge;
  if(!(extent>minWidth*2)||router.segment(own,anchor,minWidth))return null;
  const candidates=[];
  for(let side=extent;side>2*r;side-=r*.4){
    const point=at(-3*r,side),end=at(1.5*r,side);
    const heading=bearing(own,point),change=Math.abs(signed(heading-own.h));
    if(change>55||line.index(point)!==leg.lane||line.index(end)!==leg.lane||
       !router.segment(own,point,edge)||!router.segment(point,end,minWidth))continue;
    const aim=at(3*r,side),fire=obs.lineOfFire;
    if(distance(point,aim)>range||router.clearance(aim)<router.margin||
       !fire.mainClear(point,aim)||!fire.secondaryClear(point,aim))continue;
    // Leave room to steer on the next engagement, then favour the least
    // expensive change of course. Reject a one-way pocket, even if its
    // entrance alone is clear.
    const room=Math.min(router.clearance(point),router.clearance(end),router.clearance(at(0,side)));
    candidates.push({kind:'covered_passage',point,end,heading,room,lane:leg.lane,side:leg.side,
      score:Math.min(2,room/r)-change/90});
  }
  for(const c of candidates.sort((x,y)=>y.score-x.score)){
    const trace=delay=>{
      let ship=own,passed=false;
      const controls={...obs.applied,navigationWait:Math.max(delay,obs.applied.navigationWait||0)};
      const poses=[[own.x,own.n,own.h]];
      const bound=Math.min(125,2*(depth+2*r)/(top*K));
      for(let t=0;t<bound;t+=.5){
        if(!passed&&distance(ship,c.point)<=1.5)passed=true;
        const goal=passed?c.end:c.point;
        ship=planner.advance(ship,controls,[],{mode:'heading',heading:bearing(ship,goal),gear:4},
          .5,planner.motion,obs.now+t);
        poses.push([ship.x,ship.n,ship.h]);
        if(passed&&distance(ship,c.end)<=r*.5)return Math.min(...router.field.capsule(poses));
      }
      return -Infinity;
    };
    const gap=trace(0);
    if(gap<edge)continue;
    const late=trace(.5);
    if(late>=edge)return {...c,clearanceKm:gap,delayedClearanceKm:late};
  }
  return null;
}
function fireContact(obs,enemy,seconds,radius){
  const own=obs.own,d=distance(own,enemy);
  const project=travel(enemy,seconds),future=distance(travel(own,seconds),project);
  const sight=obs.lineOfFire.secondaryClear(own,enemy);
  const bearingNow=bearing(own,enemy),rel=signed(bearingNow-own.h);
  return {enemy,d,project,future,rel,bearing:bearingNow,sight,inRange:d<=radius&&sight};
}
// An arc may stay open for every sample yet end so far out that the
// following turn cannot preserve it. Compare radial motion over the
// ship's turn and settling time. The nominated gun target does not own
// this test: a second group closing into the same station can replace it.
function leavingStation(productive,radius,reach,centre){
  if(!productive.length||!(reach>centre&&radius>0))return false;
  const best=Math.min(...productive.map(q=>q.d));
  const next=Math.min(...productive.map(q=>q.future));
  return best>=centre&&next>best+radius*.5&&next>=reach-2*radius&&
    productive.some(q=>Math.abs(q.rel)>=90&&q.future>q.d+radius);
}
// Do not value a boost which will expire before we can swing back.
// Full broadside and obstacles are checked along the actual turn below.
function needCourse(obs,decision,model,previous,reviewImpacts=false){
  const line=obs.engagementLine,c=decision.combo,s=decision.strategy,r=obs.secondaryRangeKm;
  if(!line||!obs.combatProfile||!obs.secondaryRangeKnown||!(r>0)||!obs.lineOfFire?.secondaryClear||
      !c||!s||obs.own.obstructed||obs.grounded||obs.torpedoViewTarget||interruptsManeuver(obs)||
      obs.terminalDestination||obs.terminalThreat||obs.executionFeedback?.collision||
      obs.executionFeedback?.ownConstraint?.collision||line.homeDefense?.returning||
      s.urgentContact||s.withholdMainForEmergency||s.crossfireCourse?.controlled||
      s.engagementWindow?.converging||s.engagementWindow?.reserved?.reason==='last_protected_exit'||
      s.openingDeparture?.active||obs.openingDeparture?.active||obs.impacts?.size&&!reviewImpacts)return null;
  const top=model.motion.propulsion.max_forward,radius=model.motion.turning_radius_km;
  if(!(radius>0&&top>0))return null;
  const own=obs.own,helm=1/Math.max(.01,model.motion.rudder_rate_per_second);
  const horizon=clamp(helm+2*radius/(top*K*.78),24,44);
  const sustained=Math.min(r,obs.sustainedSecondaryRangeKm>0?obs.sustainedSecondaryRangeKm:r);
  const seen=obs.enemies.filter(visible);
  const contacts=seen.filter(e=>distance(own,e)<=(obs.mainRangeKm||r)+radius*2)
    .map(e=>fireContact(obs,e,horizon,sustained));
  if(!contacts.length)return null;
  const productive=contacts.filter(q=>q.inRange);
  // The local fight can change identity without terminating the return.
  // The firing target and the destination may be different opponents.
  let subject=contacts.find(q=>q.enemy.id===line.courseSubject)||
    contacts.find(q=>q.enemy.id===c.target)||contacts.find(q=>q.enemy.id===line.blockedApproach);
  // The fire order remains unbound while the original ship is hidden.
  // A second *observed* ship in the same quarter can support finishing
  // an already established return, subject to the normal sweep below.
  if(!subject&&previous?.reason==='return_to_battery_range'&&previous.battle===obs.battleId&&
      obs.now>=previous.now&&obs.now-previous.now<=previous.response&&
      obs.combatProfile.solver==='secondary_surface'&&previous.direction&&previous.sector){
    const lost=obs.enemies.find(e=>e.active&&e.visible===false&&
      (e.id===line.courseSubject||e.id===c.target||e.id===previous.id));
    if(lost&&lost.lastSeenAge<=previous.response){
      const guide=bearing(own,previous.sector);
      const same=contacts.filter(q=>q.sight&&Math.abs(signed(guide-q.bearing))<=45&&
        Math.sign(q.rel)===previous.direction);
      subject=same.find(q=>q.enemy.id===previous.id)||same.sort((a,b)=>a.d-b.d)[0];
    }
  }
  if(!subject)return null;
  const held=contacts.find(q=>q.enemy.id===previous?.id);
  if(held&&held.d<=subject.d+radius*2&&held.sight)subject=held;
  const clear=contacts.filter(q=>q.sight).sort((a,b)=>a.d-b.d);
  if(clear[0]&&(!subject.sight||clear[0].d+radius*2<subject.d))subject=clear[0];
  const plan=line.nextEngagement;
  // Only move the steering reference after a confirmed removal. A
  // nearer productive group must still win when the flank changes.
  const successor=plan?.phase==='handoff'&&contacts.find(q=>q.enemy.id===plan.to&&q.sight);
  if(successor&&successor.d<=subject.d+2*radius)subject=successor;
  const swinging=previous?.swing&&held?.sight&&held.d>sustained&&held.d<=subject.d+2*radius&&
    !productive.length&&Math.abs(held.rel)>60;
  if(swinging)subject=held;
  // Greece 366: a briefly unspotted group behind the headland
  // must not give a distant fallback target control of the bow.
  const nearMissing=obs.enemies.some(e=>e.active&&e.visible===false&&Number.isFinite(e.lastSeenAge)&&
    e.lastSeenAge>=0&&e.lastSeenAge<=horizon&&distance(own,e)<sustained-radius&&
    distance(own,e)+2*radius<subject.d);
  if(subject.d>sustained&&(nearMissing||contacts.some(q=>q.d<sustained*.8)))return null;
  const close=contacts.some(q=>q.d<Math.max(6,2*radius+3)&&q.sight);
  if(close)return null;
  const {rel,d,future,enemy}=subject;
  const opening=future>d+.1,stern=Math.abs(rel)>90;
  const nextEnd=decision.forecast?.terminalTargetDistance;
  const losing=Number.isFinite(nextEnd)&&c.target===enemy.id&&nextEnd>=Math.max(d+.1,sustained-.25);
  const working=productive.some(q=>q.future<=sustained-.2&&q.future<=q.d+radius);
  const screened=!subject.sight&&!productive.length&&d<=sustained;
  const goal=headingOf(own,c,seen.find(e=>e.id===c.target));
  const receding=Number.isFinite(goal)&&Math.abs(signed(goal-subject.bearing))>92;
  const riskShips=seen.filter(e=>big(e)&&distance(own,e)<=(cruiser(obs)?CRUISER_REVIEW_KM:16)+top*K*horizon);
  const recover=(stern||d>sustained&&Math.abs(rel)>60)&&opening&&future>=sustained-.2&&d>=sustained*.62;
  const driveOut=(losing||receding)&&d>=sustained*.82;
  const centre=s.engagementWindow?.centre??sustained*.62;
  const fading=obs.combatProfile.solver==='secondary_surface'&&c.gear>0&&stern&&
    leavingStation(productive,radius,sustained,centre);
  const underway=previous&&previous.battle===obs.battleId&&previous.now<=obs.now&&
    previous.id===enemy.id&&Math.abs(rel)>58&&d>sustained*.8;
  const fork=riskShips.length>=2&&d>Math.max(7,sustained*.64)&&
    !working&&Math.abs(rel)<105&&d>=sustained*.85;
  // A single outgoing contact can mask the loss of the rest of the
  // engagement. Keep its guns and threat in the forecast while valuing
  // a second usable line before that first ship disappears.
  const link=obs.combatProfile.solver==='secondary_surface'&&stern&&productive.length>0&&
    contacts.some(q=>q.sight&&Math.abs(q.rel)>95&&q.d<=sustained+radius&&
      q.future>Math.max(sustained,q.d+.5*radius)&&productive.some(h=>h!==q));
  if(!screened&&!recover&&!driveOut&&!underway&&!fork&&!link&&!fading)return null;
  if(working&&!screened&&!driveOut&&!link&&!fading)return null;
  if(!link&&!fading&&productive.some(q=>q.enemy.id!==enemy.id&&q.future<=sustained&&Math.abs(q.rel)<145))return null;
  // A fresh unmasked threat owns the approach if no timely turn out is possible.
  const reason=screened?'open_secondary_route':recover||driveOut||underway||link||fading?'return_to_battery_range':'isolate_flank';
  return {reason,subject,contacts,ships:seen,top,horizon,helm,sustained,radius,riskShips,working,link,fading,underway:!!underway,
    detached:!productive.length&&subject.d>sustained&&subject.sight&&contacts.every(q=>q.d>sustained)};
}

function contactsAt(obs,intent,sec){
  const forecast=new Map();
  for(const e of intent.ships){
    const q=travel(e,sec);
    const p=obs.waterGap&&obs.waterGap(q)<0?e:q;
    forecast.set(e.id,{...e,x:p.x,n:p.n});
  }
  return forecast;
}
// Independent of our selected target. A gun which was masked can come
// into play when either ship passes the island. A single observed shot
// never turns off unobserved enemy mounts.
function flankExposure(obs,ship,rows,t){
  let worst=0,focused=0,beam=0,live=0,near=0,reach=0;
  const bearings=[];
  for(const e of rows){
    if(!visible(e)||!big(e))continue;
    const d=distance(ship,e),limit=cruiser(obs)?CRUISER_REVIEW_KM:16;
    if(d>Math.min(limit,e.profile?.range??limit)||!incomingLine(obs,e,ship,e))continue;
    const w=timeFactor(e.fireCycle,t),closeness=clamp((limit+1-d)/(limit-9),.14,1);
    const weight=w*closeness*pauseFactor(e.exchangeClock,d,t);
    const h=bearing(ship,e),aspect=axis(h-ship.h);
    const armed=Math.max(e.fireCycle?.guardIn||0,protectedThrough(e.exchangeClock,d))<=t+.5;
    if(armed)live++;
    reach+=weight;
    if(armed&&aspect>=60&&d<=12)beam++;
    if(armed&&d<=12)near=Math.max(near,aspect);
    worst=Math.max(worst,weight*clamp((aspect-34)/30,0,1.4));
    for(const q of bearings)focused=Math.max(focused,Math.min(weight,q.weight)*clamp((axis(q.h-h)-FOCUS_SPREAD_DEG)/35));
    bearings.push({weight,h});
  }
  return {worst,focused,beam,near,live,reach};
}

// Each physical secondary mount is assigned once, in the same order
// used at execution. Two contacts on the same bearing do not create
// another battery. Coverage for the next target is evaluated separately.
function batteryOutput(planner,own,contacts,priority,clear,weight,allocated=null){
  const a=planner.secondaryAllocator?.(own,contacts,priority,[],clear);
  if(!a?.allocations||a.opportunityKnown===false)return null;
  let total=0,weighted=0;
  for(const row of a.allocations){
    if(!(row.fraction>0&&Number.isFinite(row.fraction)))continue;
    const t=contacts.length===1?contacts[0]:contacts.find(c=>String(c.id)===String(row.targetId));
    if(!t&&row.targetId!=null)return null;
    total+=row.fraction;
    if(t&&allocated)allocated(t,row.fraction);
    // A coverage-only model can report a fraction without its recipient.
    // Do not assign that fraction the closest target's range bonus.
    weighted+=row.fraction*(t?weight(t):Math.min(...contacts.map(weight)));
  }
  return {total,weighted};
}

// Inspect one fully moving hull. Samples of fire opportunity are sparse,
// but land, vessel, shell and torpedo safety retain the normal cadence.
function preview(obs,director,intent,router,combo,waypoint,samples,next=null){
  const step=director.planner,field=router.field;
  const start=obs.own,applied={...obs.applied},horizon=intent.horizon;
  const bank=director.model.mounts.filter((m,i)=>obs.bank?.[i]?.available!==false);
  const poses=[[start.x,start.n,start.h]];
  const states=intent.exchange||intent.maneuver?[start]:null,steps=states?[[applied.gear,applied.rudder]]:null;
  let own=start,gun=0,sec=0,risk=0,excess=0,overlap=0,near=0,beam=0,stack=0;
  let lateGun=0,lateSide=0,lateN=0,lateSpan=0,openRun=0,lateRange=null;
  let backup=0,lateBackup=0,nextFire=0,currentFire=0,linkedFire=0;
  let output=0,lateOutput=0;
  const returning=intent.reason==='return_to_battery_range'&&obs.combatProfile?.solver==='secondary_surface';
  const envelope=returning?{rangeKm:intent.sustained,responseSeconds:intent.helm+intent.radius/(K*intent.top)}:null;
  let minShip=Infinity,dead=false,count=0,first=null,firstGun=null,dist=intent.subject.d,unknown=false;
  const foe=intent.subject.enemy;
  const steer=combo.mode==='track'?obs.enemies.find(x=>x.id===combo.target&&visible(x)):null;
  const moving=steer?[{...steer}]:obs.enemies;
  for(let tick=1;tick<=Math.ceil(horizon*2);tick++){
    const t=tick*.5,last=own;
    if(steer)Object.assign(moving[0],travel(steer,t-.5));
    const order=next&&t>next.after?next.combo:combo;
    own=step.advance(own,applied,moving,order,.5,step.motion,obs.now+t-.5);
    if(!Number.isFinite(own.x+own.n+own.h))return null;
    poses.push([own.x,own.n,own.h]);
    if(states){states.push(own);steps.push([applied.gear,applied.rudder]);}
    if(courseSegmentBlocked(obs.torpedoGuard,last,own,t-.5,.5))dead=true;
    if(tick%8&&tick<Math.ceil(horizon*2))continue;
    let enemies=samples.get(t);
    if(!enemies){enemies=contactsAt(obs,intent,t);samples.set(t,enemies)}
    if(intent.skipBlocked&&field.poseGap?.(own.x,own.n,own.h)<router.trackingKm)return null;
    const main=intent.exitWaypoint||enemies.get(foe.id);
    if(!main)return null;
    dist=distance(own,main);
    const h=flankExposure(obs,own,enemies.values(),t);
    // A turn through a recently seen, still reachable battery cannot
    // borrow certainty from a brief loss of vision.
    if(t<=16&&obs.lastSeenBattleships?.length&&possibleBeam(own,obs.lastSeenBattleships,t,obs.lineOfFire))unknown=true;
    risk+=h.worst;overlap+=h.focused;stack+=Math.max(0,h.reach-2);
    if(t<=Math.max(16,horizon*.65))excess=Math.max(excess,h.worst);
    near=Math.max(near,h.near);beam+=h.beam;
    let available=0,side=0,second=0,quality=0;
    const firing=returning&&step.secondaryAllocator?[]:null;
    for(const q of intent.contacts){
      const target=enemies.get(q.enemy.id),d=distance(own,target);
      minShip=Math.min(minShip,d);
      const angle=signed(bearing(own,target)-own.h);
      if(d<=intent.sustained&&obs.lineOfFire.secondaryClear(own,target)){
        // Use the current ship's real independent mounts when available.
        const a=step.secondaryAllocator?.(own,[target],target.id,[],obs.lineOfFire.secondaryClear);
        const use=a?.allocations?.reduce((s,x)=>s+x.fraction,0)??clamp((axis(angle)-10)/20);
        if(intent.transition){
          if(target.id===intent.transition.from)currentFire+=use;
          if(target.id===intent.transition.to)nextFire+=use;
          if(target.id===(t<intent.transition.seconds?intent.transition.from:intent.transition.to))
            linkedFire+=use;
        }
        second=Math.max(second,Math.min(side,use));
        side=Math.max(side,use);
        if(use>0&&firing)firing.push(target);
        if(returning&&use>0){
          // Use the same distance and exit-reserve discount as the
          // primary rollout. Do not count one mount once per contact.
          const effect=secondaryRangeOpportunity(own,target,envelope);
          quality=Math.max(quality,use*effect.weight);
        }
        if(use>.15&&first===null)first=t;
      }
      if(d<=(obs.mainRangeKm??16)&&obs.lineOfFire.mainClear(own,target))
        available=Math.max(available,bank.filter(m=>canBear(m,angle)).length/Math.max(1,bank.length));
    }
    if(firing?.length>1){
      const output=batteryOutput(step,own,firing,combo.target,obs.lineOfFire.secondaryClear,
        e=>secondaryRangeOpportunity(own,e,envelope).weight);
      if(output){
        side=output.total;
        quality=output.weighted;
      }
    }
    if(t>=horizon*.65){
      if(lateRange===null)lateRange=dist;
      lateGun+=available;lateSide+=side;lateBackup+=second;lateOutput+=quality;lateN++;
      openRun=available||side?openRun+1:0;
      lateSpan=Math.max(lateSpan,openRun);
    }
    if(available>0&&firstGun===null)firstGun=t;
    gun+=available;sec+=side;backup+=second;output+=quality;count++;
  }
  const gap=Math.min(...field.capsule(poses)),margin=router.trackingKm??.3;
  const head=signed(bearing(own,intent.exitWaypoint||travel(foe,horizon))-own.h);
  const away=clamp(-Math.cos(head*rad));
  const gain=intent.subject.d-dist;
  const open=Math.max(0,dist-intent.sustained*.88);
  const tail=clamp(open/Math.max(1,intent.radius*2.5));
  const steering=clamp((own.speed||0)/intent.top);
  const late=steering*Math.cos(head*rad);
  const cost=1.2*risk/count+1.05*excess+.75*overlap/count+.65*stack/count+.21*beam;
  const effective=returning?.5*(sec+output)/count:sec/count;
  const score=.66*gun/count+1.25*effective+.29*clamp(gain,-3,3)+
    tail*(.52*late-.75*away)+.15*steering-cost;
  return {combo,gap,margin,dead,unknown,minShip,states,steps,poses:intent.inspectGuns?poses:null,
    ...(intent.outlet?{outlet:{state:own,controls:applied}}:{}),gun:gun/count,sec:sec/count,first,firstGun,gain,dist,away,
    lateGun:lateGun/lateN,lateSide:lateSide/lateN,lateSpan,backup:backup/count,lateBackup:lateBackup/lateN,closing:lateRange>dist,
    nextFire:nextFire/count,currentFire:currentFire/count,linkedFire:linkedFire/count,
    output:returning?output/count:undefined,lateOutput:returning?lateOutput/lateN:undefined,
    finalRangeGain:lateRange-dist,
    stack:stack/count,overlap:overlap/count,risk:risk/count,peak:excess,beam,near,score,cost,
    end:{x:own.x,n:own.n,h:own.h,speed:own.speed}};
}
function comparable(v){
  return v&&!v.dead&&!v.unknown&&v.gap>=v.margin&&v.minShip>1&&Number.isFinite(v.score);
}
// Compare the complete path to a usable firing quarter, not its
// worst bearing. The same sequence of helm and telegraph orders must
// handle every possible release. A shot at a later time gets a new
// lead. Dispersed rounds already in flight have their own checks.
function exchangeReturn(intent,ref,candidate,plan=intent.exchange){
  if(!plan?.sources?.length||plan.remote?.length||plan.shadows?.length||
     !comparable(ref)||!comparable(candidate)||!ref.states||!candidate.states||
     ref.states.length!==candidate.states.length||candidate.finalRangeGain<=0||
     !(candidate.gain>ref.gain||candidate.lateSide>ref.lateSide))return null;
  const evaluate=v=>{
    const risk=firingWindows(plan,v.states,intent.radius,intent.helm);
    if(!risk||!Number.isFinite(risk.value))return null;
    const guns=.66*v.gun+1.25*(v.sec+v.output)/2;
    const exit=.66*v.lateGun+1.25*(v.lateSide+v.lateOutput)/2;
    const range=Math.max(0,v.dist-intent.sustained);
    const closing=Math.max(0,v.finalRangeGain);
    // Only count the distance which can be turned into useful contact.
    const carry=closing/(closing+range+intent.radius);
    const fire=guns+.5*exit+carry;
    const light=plan.obs.combatProfile?.role==='secondary_cruiser';
    const unknown=v===ref?0:additionalPressure(plan,ref.states,v.states);
    const loss=(risk.value+unknown)*(light?1.25:1);
    const value=fire/(1+loss);
    if(!Number.isFinite(value))return null;
    return {value,fire,load:loss,peak:risk.peak,overlap:risk.squeeze,conflict:risk.firstConflict,...(unknown?{unknown}:{})};
  };
  const base=plan===intent.exchange?(ref.exchangeValue??=evaluate(ref)):(ref.workingValue??=evaluate(ref));
  const next=evaluate(candidate);
  if(!base||!next||!(next.value>base.value)||!(next.fire>0))return null;
  return {base,next,advantage:next.value-base.value};
}
// Compare the next turn before applying the geometric fallback. A ship
// already out of range can spend a turning radius and still regain the
// firing quarter well before a continued withdrawal. Require a closing
// final leg, a powered exit, no worse bank and a checked gun on the way.
function movingReturn(intent,ref,v){
  const plan=intent.maneuver;
  if(!plan||!comparable(ref)||!comparable(v)||!(ref.dist>intent.sustained&&
     ref.finalRangeGain<=0&&v.finalRangeGain>0&&v.gain>ref.gain&&v.end.speed>0&&v.closing&&
     v.sec>=ref.sec&&v.lateSide>=ref.lateSide&&v.gun>=ref.gun&&v.lateGun>0&&v.lateGun>=ref.lateGun))return null;
  return exchangeReturn(intent,ref,v,plan);
}
// A stern-on target can be overtaking us. Retain a working intercept.
function productiveIntercept(row,intent){
  return comparable(row)&&row.dist<=intent.sustained-.5*intent.radius&&row.gain>0&&
    row.lateSide>.15&&row.lateSpan>=2&&row.beam===0&&row.near<=45&&row.stack===0&&row.overlap<.20;
}
function courseLimit(v){
  if(!v)return 'unavailable';
  if(v.dead)return 'torpedo';
  if(v.unknown)return 'unseen_battery';
  if(v.gap<v.margin)return 'terrain';
  if(v.minShip<=1)return 'ship';
  return 'no_forecast';
}
function permitted(candidate,ref,mode,record=null){
  const decline=reason=>{record?.(reason);return false;};
  if(!comparable(candidate))return decline(courseLimit(candidate));
  if(candidate.beam>ref.beam)return decline('broadside');
  if(candidate.near>Math.max(ref.near+1,45))return decline('close_angle');
  // We can cross a distant firing fan once, with way on, when the
  // projected bearing closes again. Do not relax the close or simultaneous
  // exposure guards to gain a particular gun target.
  const passage=mode==='return_to_battery_range'&&candidate.beam===0&&
    candidate.near<=45&&!candidate.stack&&candidate.overlap<.15&&candidate.away<.16&&
    candidate.gain>ref.gain+.6&&candidate.end.speed>0;
  if(candidate.peak>Math.max(passage?.78:.55,ref.peak+.10))return decline('peak_fire');
  if(candidate.overlap>Math.max(.55,ref.overlap+.14)||candidate.stack>ref.stack+.18)
    return decline('crossfire');
  // No crossing a loaded broadside simply to gain ground. A distant
  // pass is weighed at its actual range; close exposure has its own veto.
  if(mode==='isolate_flank')return candidate.cost+.2<ref.cost&&candidate.gain>=ref.gain-.45&&
    candidate.sec>=ref.sec-.1&&candidate.gun>=ref.gun-.25||decline('flank_gain');
  if(mode==='open_secondary_route')return candidate.first!==null&&
    (ref.first===null||candidate.first+3<ref.first)&&candidate.sec>ref.sec+.08||
    candidate.waterGain>ref.waterGain+.35&&candidate.gun>=ref.gun-.2&&ref.first===null||decline('no_opening');
  return (candidate.gain>ref.gain+.22||candidate.away+.35<ref.away||candidate.sec>ref.sec+.12)&&
    candidate.sec>=ref.sec-.10||decline('no_reentry_gain');
}
function physicalHold(path,baseline,mode,returning=false,timed=null){
  const brief=returning&&mode==='return_to_battery_range'&&path?.closestArmedPass>12&&
    path.armedOverlap===0&&path.maxDualRun===0&&path.terminalSpeed>0;
  if(!path||!baseline)return 'missing_path';
  if(path.newTerrainCollision)return 'terrain';
  if(path.shipCollision)return 'ship';
  if(path.torpedoRisk)return 'torpedo';
  if(path.collision)return 'collision';
  if(path.freedom==='pinned'||path.freedom==='dead_end')return path.freedom;
  if(path.marginConflict)return 'clearance';
  if(timed&&mode==='return_to_battery_range'&&path.flightExposure<=baseline.flightExposure+.001&&
     path.nearTorpedo<=baseline.nearTorpedo&&path.terminalSpeed>0)return null;
  if(path.maxDualRun>baseline.maxDualRun||path.maxDualRun>=2)return 'crossfire';
  if(!brief&&path.bbExposure>baseline.bbExposure+.04)return 'broadside';
  if(path.peakCloseAngle>Math.max(43,baseline.peakCloseAngle+1))return 'close_angle';
  if(path.flightExposure>baseline.flightExposure+.001)return 'incoming';
  // Greece 458: maintaining a stationary bearing won on excess over
  // 30 degrees from distant batteries, even though the forward route
  // never exposed a broadside and kept the close BB below 22 degrees.
  if(mode==='regain_sea_room'&&path.peakCloseAngle<=40&&path.bbExposure<=baseline.bbExposure+.04&&
     !path.maxDualRun&&path.rangedExposure<=baseline.rangedExposure+.02&&
     path.terminalSpeed>Math.max(0,baseline.terminalSpeed))return null;
  const budget=mode==='return_to_battery_range'?4:1;
  return (brief||path.exposedSeconds<=baseline.exposedSeconds+budget)?null:'exposure_time';
}
function physical(path,baseline,mode,returning=false){
  return physicalHold(path,baseline,mode,returning)===null;
}
function summary(row){
  return {heading:row.combo.heading,gear:row.combo.gear,score:row.score,endRange:row.dist,rangeGained:row.gain,
    firstSecondary:row.first,firstMain:row.firstGun,secondary:row.sec,main:row.gun,nextContact:row.backup,overlap:row.overlap,stack:row.stack,near:row.near,
    beam:row.beam,turnPeak:row.peak,gap:row.gap,clear:comparable(row),timedTurn:row.timedTurn,
    weightedSecondary:row.output,lateWeightedSecondary:row.lateOutput};
}
// Holding an exposed patch of water and reversing under cover with
// both batteries working are very different starting points. Compare
// the proposed exit to the actual order, not to an idle stationary hull.
function productiveAstern(obs,c,current,base){
  return obs.combatProfile?.solver==='secondary_surface'&&c?.gear<0&&!!c.target&&
    comparable(current)&&current.sec>=.35&&current.gun>=.5&&current.lateSide>=.2&&
    !current.beam&&current.near<=45&&current.minShip>=2.1&&
    !!base&&!base.collision&&!base.shipCollision&&!base.newTerrainCollision&&
    !base.marginConflict&&!base.torpedoRisk&&!base.nearTorpedo&&!base.maxDualRun&&
    !base.flightExposure&&base.freedom!=='dead_end'&&base.freedom!=='pinned';
}

function improvesStation(current,v){
  // A materially safer outlet may spend some fire, but merely reaching
  // wider water must not break the exchange or open a close broadside.
  if(v.beam>current.beam||v.near>Math.max(40,current.near+1))return false;
  const safer=v.cost+.18<current.cost&&v.stack<=current.stack&&v.overlap<=current.overlap;
  return safer||v.sec>=current.sec-.04&&v.gun>=current.gun-.04&&
    v.lateSide>=current.lateSide-.08&&v.cost<=current.cost+.04;
}
// The independent helm guard covers the next 16 seconds. The entrance
// to a turning pocket and the powered exit must BOTH be navigable.
function coastalTraffic(obs,poses,map,margin,hull){
  const width=map?.widthKm,height=map?.heightKm;
  if(!(width>0&&height>0&&margin>0)||!poses?.length||!hull)return false;
  const tracks=[];
  for(const p of obs.torpedoes||[]){
    const error=p?.uncertaintyKm??.05;
    if(!p||![p.x,p.n,p.speed,p.h,error].every(Number.isFinite)||p.speed<0||p.speed>150||error<0)return false;
    tracks.push({x:p.x,n:p.n,vx:p.speed*K*Math.sin(p.h*rad),vn:p.speed*K*Math.cos(p.h*rad),error,spread:0});
  }
  let prior;
  for(let i=0;i<poses.length;i++){
    const t=i*.5,[x,n,h]=poses[i];
    if(!(hullBoundaryGap(x+width/2,n+height/2,h,width,height,hull)>=margin))return false;
    for(const a of obs.allies||[]){
      const gap=hullPairGap(x,n,h,a.x+a.vx*t,a.n+a.vn*t,a.h,hull,a.hull)-.01*t;
      if(!(gap>=margin))return false;
    }
    if(tracks.length){
      const cur={x,n,h};
      if(prior&&tracks.some(k=>segmentConflict(prior,cur,t-.5,.5,k,hull)))return false;
      prior=cur;
    }
  }
  return true;
}
// Compare a complete turn from rest, rather than repeatedly comparing a
// stationary hull with a first forward leg that can only reach the bank.
// A recorded leg is only a direction and a fixed reversal point in time.
// The controller rechecks the rest of the path before issuing each order.
function coastalTurn(obs,decision,director,router,waypoint){
  const {own}=obs,{combo:c,strategy:s}=decision,model=director.model;
  const previous=director.coastalTurn;
  director.coastalTurn=null;
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.battleId||!obs.engagementLine||
     !obs.secondaryRangeKnown||!obs.lineOfFire?.mainClear||!obs.lineOfFire?.secondaryClear||
     !router?.field?.capsule||!router.clearance||!router.trackingKm||!waypoint||!c||
     !['heading','route','track'].includes(c.mode)||obs.torpedoViewTarget||obs.grounded||
     own.obstructed||obs.terminalDestination||obs.terminalThreat||obs.openingDeparture?.active||
     director.clearanceRecovery||director.shoreRelease?.active?.length||obs.engagementLine.homeDefense?.returning||
     s.urgentContact||s.crossfireCourse?.controlled||s.withholdMainForEmergency||s.torpedoPostureHull||
     obs.executionFeedback?.collision||obs.executionFeedback?.ownConstraint?.collision||
     obs.evasionCommitted||interruptsManeuver(obs)||obs.unresolvedTorpedoCount||!obs.bank?.length)return null;
  const radius=model.motion.turning_radius_km,top=model.motion.propulsion.max_forward;
  const rate=model.motion.rudder_rate_per_second,range=obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm;
  if(!(radius>0&&top>0&&rate>0&&range>0&&Number.isFinite(obs.now)))return null;
  const prior=previous?.battle===obs.battleId&&obs.now>=previous.last&&obs.now-previous.last<=1.5&&
    obs.now<previous.until&&distance(own,previous.start)<radius*3?previous:null;
  // An interruption revokes the commanded manoeuvre. Bound a replan by
  // the distance already backed, not time spent waiting for the engine.
  const limit=director.backingLimit;
  const samePocket=limit?.battle===obs.battleId&&obs.now>=limit.began&&
    obs.now<limit.until&&distance(own,limit.start)<radius*3;
  if(!prior&&(Math.abs(own.speed)>9.5||s.gearFloorReason!=='low_speed_close_quarters'))return null;
  const gap=router.clearance(own);
  if(!Number.isFinite(gap)||gap>radius*1.65||gap<router.trackingKm||
     prior&&gap>radius*1.35&&own.speed>.5*top)return null;
  const ships=obs.enemies.filter(visible);
  if(ships.some(e=>distance(own,e)<2*radius+3))return null;
  const gun=ships.find(e=>e.id===c.target);
  const focus=gun||(ships.length?ships.reduce((a,b)=>distance(own,a)<distance(own,b)?a:b):null);
  const horizon=prior?Math.max(16,Math.ceil((prior.until-obs.now)*2)/2):
    clamp(Math.ceil(5/rate+4*radius/(top*K)+model.motion.propulsion.spool_forward),48,68);
  const intent={top,radius,horizon,ships,subject:{enemy:focus,d:distance(own,focus||waypoint)},
    exitWaypoint:focus?null:waypoint,outlet:true,maneuver:true,
    contacts:ships.map(enemy=>({enemy})),sustained:range,inspectGuns:true};
  const cache=new Map();
  const forecast=(order,next,lag=0)=>preview(lag?{...obs,applied:{...obs.applied,
    navigationWait:Math.max(lag,obs.applied.navigationWait||0)}}:obs,director,intent,router,order,waypoint,cache,next);
  const original=forecast(c);
  if(!original)return null;
  let baseline=director.navigationRollout(obs,c,waypoint,null,true);
  const pinned=!comparable(original)||baseline.freedom!=='free'||!!baseline.newTerrainCollision;
  const stationary={mode:'heading',heading:own.h,gear:0,side:c.side,target:c.target};
  const hold=pinned&&forecast(stationary);
  const ref=comparable(hold)?hold:original;
  if(!comparable(ref))return null;
  if(ref===hold)baseline=director.navigationRollout(obs,stationary,waypoint,null,true);
  intent.skipBlocked=true;
  if(!prior&&(productiveAstern(obs,c,original,baseline)||!pinned&&ref.sec>=.45||
     c.gear>1&&!pinned&&baseline.freedom==='free'&&!baseline.collision&&comparable(ref)||
     !pinned&&ref.end.speed>=.5*top&&comparable(ref)&&ref.gain>radius))return null;
  const guard=obs.impacts?.size&&incomingPass(obs.impacts,ref.poses,director.planner.torpedoHull);
  if(obs.impacts?.size&&!guard)return null;
  // A reload just beyond the helm guard must already be considered
  // when choosing the backing leg. Compare the next actual firing
  // opportunity, not the best possible arc after an entire turn.
  const guns=q=>{
    if(!gun)return null;
    const w=batteryWindow(obs,model,gun,q.poses);
    if(!w||w.first===null)return w;
    const available=w.opportunities.filter(p=>p.t<=w.first+1);
    const best=available.at(-1);
    return {...w,at:best.t,best:best.guns,opportunities:available};
  };
  const expected=guns(ref);
  const until=prior?.until??obs.now+horizon,origin=prior?.start??{x:own.x,n:own.n};
  const margin=router.trackingKm+.06;
  const choices=[];
  const oblique=(h,g)=>({mode:'heading',heading:wrap(h),gear:g,target:c.target,side:c.side});
  // In cover the way out may cross a sector after the next steering
  // decision. Re-evaluate projected launches, arrivals and actual
  // displacement. A change of camera subject cannot cancel the exit.
  const plan=pinned&&returnAssessment(obs,director.planner.torpedoHull);
  let baseRisk;
  function guarded(v){
    if(!plan||!comparable(ref)||v.end.speed<top*.6||v.overlap>ref.overlap||v.stack>ref.stack)return false;
    const risk=firingWindows(plan,v.states,radius,1/rate);
    if(!risk||risk.dual||risk.trapped)return false;
    baseRisk??=firingWindows(plan,ref.states,radius,1/rate);
    if(!baseRisk)return false;
    for(let j=0;j<risk.lines.length;j++){
      const q=risk.lines[j],old=baseRisk.lines[j];
      if(q.stalled>old.stalled||q.critical>old.critical||q.aimed&&q.peak>old.peak)return false;
    }
    return risk.value<=baseRisk.value||!risk.lines.some(q=>q.open||q.flat);
  }
  function fits(v,held){
    if(!comparable(v)||v.gap<margin||v.minShip<2*radius+.65||
       (v.beam>ref.beam||v.near>Math.max(ref.near,45)||v.peak>Math.max(.55,ref.peak+.06))&&!guarded(v)||
       v.overlap>ref.overlap+.1||v.stack>ref.stack+.1||v.end.speed<top*.48||
       router.clearance(v.end)<(router.manoeuvreKm||.34)||
       guard&&!passesIncoming(guard,incomingPass(obs.impacts,v.poses,director.planner.torpedoHull)))return false;
    if(!held&&!pinned&&(v.gun<ref.gun-.15||v.sec<ref.sec-.10))return false;
    return !expected||pinned&&expected.first>16||retainsWindow(expected,guns(v));
  }
  function consider(initial,exit,at,held){
    const stern=at-obs.now;
    if(stern>0&&(own.speed>9.5||s.gearFloorReason&&s.gearFloorReason!=='low_speed_close_quarters'||
        !held&&s.gearFloor>=0))return;
    const first=stern>0?oblique(initial,-1):oblique(exit,4);
    const next=stern>0?{after:stern,combo:oblique(exit,4)}:null;
    if(!opensFiringLine(obs.lineReview,first)||director.intentBlocked?.(first,obs.now))return;
    const v=forecast(first,next);
    if(!fits(v,held))return;
    if(next&&samePocket&&!held){
      const dx=Math.sin(limit.initial*rad),dn=Math.cos(limit.initial*rad);
      for(let j=1;j<v.poses.length;j++){
        const [x,n,h]=v.poses[j],[px,pn]=v.poses[j-1];
        if(j*.5>stern&&(x-px)*Math.sin(h*rad)+(n-pn)*Math.cos(h*rad)>0)break;
        if((limit.start.x-x)*dx+(limit.start.n-n)*dn>radius)return;
      }
    }
    const advance=distance(own,waypoint)-distance(v.end,waypoint);
    if(!held&&!pinned&&advance<radius*.55&&v.sec<ref.sec+.15)return;
    const room=Math.min(2*radius,router.clearance(v.end));
    const value=advance+Math.min(radius,v.gap)+v.sec+.5*v.gun-v.cost-.02*Math.max(0,stern)+
      (pinned?room:0);
    choices.push({first,next,initial,exit,at,value,v});
  }
  if(prior){
    consider(prior.initial,prior.exit,prior.at,true);
    // A newly visible battery may cover one side of the exit. Compare
    // alternative headings with the original reversal time and entrance,
    // rather than committing to fire or resetting the whole turn.
    if(!choices.length){
      for(const step of [20,-20,40,-40,65,-65,90,-90])
        consider(prior.initial,wrap(prior.exit+step),prior.at,true);
      if(!choices.length&&prior.at>obs.now){
        for(const turn of [0,45,90,-45,-90])
          consider(prior.initial,wrap(own.h+turn),Math.max(obs.now,prior.at-1/rate),true);
      }
    }
  }else{
    const exit=[-110,-70,-45,45,70,110].map(x=>wrap(own.h+x));
    // Prefer a powered turn. Only if none of those exits are viable,
    // search increasing back-off distances at the hull's own rudder rate.
    for(const h of exit)consider(own.h,h,obs.now,false);
    if(!choices.length){
      const helm=clamp(1/rate,3,6);
      for(const time of [2,3,4,5,6].map(q=>q*helm)){
        if(time>horizon*.45)break;
        for(const h of exit)consider(own.h,h,obs.now+time,false);
        // Set the first helm while backing. Keeping the bow locked on
        // its original heading can leave both bow and stern in the bay.
        if((!choices.length||pinned)&&time>=3*helm){
          for(const sign of [-1,1]){
            const astern=wrap(own.h+sign*60);
            for(const turn of [45,90,135])consider(astern,wrap(own.h+sign*turn),obs.now+time,false);
          }
        }
        if(choices.length&&(!pinned||choices.length>=4))break;
      }
    }
  }
  const pass=v=>coastalTraffic(obs,v.poses,director.map,router.trackingKm,director.planner.torpedoHull);
  for(const x of choices.sort((a,b)=>b.value-a.value).slice(0,3)){
    const {first,next,v,initial,exit,at}=x;
    if(!pass(v))continue;
    const n=director.navigationRollout(obs,first,waypoint,null,true,next,null,{points:[],outlet:v.outlet});
    if(!physical(n,baseline,'regain_sea_room')||n.nearTorpedo||n.minClear<router.trackingKm)continue;
    const delay=Math.max(.5,obs.controlLag||0),later=next&&{...next,after:next.after+delay};
    const late=forecast(first,later,delay);
    if(!fits(late,!!prior)||!pass(late))continue;
    const held=director.navigationRollout(obs,first,waypoint,null,true,later,null,{points:[],delay,outlet:late.outlet});
    if(!physical(held,baseline,'regain_sea_room')||held.nearTorpedo||held.minClear<router.trackingKm)continue;
    director.pocketProof={battle:obs.battleId,now:obs.now,first,next,outlet:v.outlet};
    director.coastalTurn={battle:obs.battleId,start:origin,last:obs.now,until,at,initial,exit};
    if(next&&!samePocket&&!prior)director.backingLimit={
      battle:obs.battleId,start:origin,began:obs.now,until,initial};
    s.engagementCourse={active:true,goal:'regain_sea_room',subject:focus?.id??null,
      reason:next?'make_turning_room':'leave_coastal_pocket',kept:!!prior,
      horizon,reference:summary(ref),selected:summary(v),destination:{x:v.end.x,n:v.end.n},
      continuationChecked:true,delayedClearanceKm:late.gap,
      changeAt:at,exitHeading:exit,weaponReleaseAuthorized:false};
    return first;
  }
  return null;
}

// A ship can stop clear of the bank but in a pocket with no speed left
// to turn. Compare the entire acceleration through the mouth of the
// pocket, rather than treating the next few metres of clearance as progress.
function pocketExit(obs,decision,director,router,waypoint,last){
  const own=obs.own,c=decision.combo,s=decision.strategy,model=director.model;
  if(!obs.combatProfile||!obs.engagementLine||!obs.secondaryRangeKnown||!(obs.secondaryRangeKm>0)||
    !obs.lineOfFire||obs.torpedoViewTarget||interruptsManeuver(obs)||obs.grounded||own.obstructed||
    obs.terminalDestination||obs.terminalThreat||obs.executionFeedback?.collision||
    obs.executionFeedback?.ownConstraint?.collision||obs.engagementLine.homeDefense?.returning||
    s.withholdMainForEmergency||s.urgentContact||s.crossfireCourse?.controlled||
    s.openingDeparture?.active||obs.openingDeparture?.active||!router.clearance)return null;
  const radius=model.motion.turning_radius_km,top=model.motion.propulsion.max_forward;
  const continuing=last?.reason==='regain_sea_room'&&last.battle===obs.battleId&&obs.now>=last.now&&
    obs.now<last.until&&distance(own,last.origin)<radius*3&&Math.abs(signed(own.h-last.heading))<85;
  const relief=router.clearance(own);
  if(!continuing&&(c.gear>1||Math.abs(own.speed)>top*.35||relief>radius*1.6))return null;
  if(continuing&&(relief>radius*1.65&&own.speed>top*.55))return null;
  const contacts=obs.enemies.filter(visible);
  const local=contacts.filter(e=>distance(own,e)<=obs.secondaryRangeKm&&
    (obs.lineOfFire.secondaryClear(own,e)||obs.lineOfFire.mainClear(own,e)));
  // When a close ship passes behind an island the water ahead still
  // needs to be cleared. Do not let a distant camera target cancel a
  // viable exit. No weapon is authorized against a screened contact.
  const group=continuing?contacts.filter(e=>distance(own,e)<=obs.secondaryRangeKm+radius):local;
  if(!group.length||group.some(e=>distance(own,e)<2.5))return null;
  const focus=group.reduce((a,b)=>distance(own,a)<distance(own,b)?a:b);
  const subject={enemy:focus,d:distance(own,focus)};
  const intent={top,radius,horizon:clamp(2*radius/(top*K)+1/model.motion.rudder_rate_per_second+
    model.motion.propulsion.spool_forward+2*radius/(top*K),40,52),ships:contacts,subject,
    contacts:contacts.map(enemy=>({enemy})),sustained:obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm,
    inspectGuns:c.gear<0};
  if(continuing)intent.horizon=Math.max(16,last.until-obs.now);
  const samples=new Map(),simulate=v=>preview(obs,director,intent,router,v,waypoint,samples);
  const current=simulate(c);
  if(!current)return null;
  const info=s.engagementCourse={active:false,goal:'regain_sea_room',subject:focus.id,rangeKm:subject.d,
    horizon:intent.horizon,reference:summary(current),reason:'no_protected_exit',weaponReleaseAuthorized:false};
  const base=director.navigationRollout(obs,c,waypoint,null,true);
  const backing=productiveAstern(obs,c,current,base);
  const gun=backing&&contacts.find(e=>e.id===c.target);
  const expected=gun?batteryWindow(obs,model,gun,current.poses.slice(0,33)):null;
  if(backing)info.productiveAstern=true;
  const keepsFire=v=>!backing||improvesStation(current,v)&&
    retainsWindow(expected,batteryWindow(obs,model,gun,v.poses.slice(0,33)));
  const offers=[],seen=[];
  const line=bearing(own,focus);
  const candidates=[own.h,own.h-20,own.h+20,own.h-30,own.h+30,own.h-40,own.h+40,own.h-65,own.h+65,
    line+director.planner.salvoPostures.stern,line-director.planner.salvoPostures.stern];
  if(continuing)candidates.unshift(last.heading);
  function evaluate(h,gear){
    const opt={target:c.target,side:c.side,gear,mode:'heading',heading:wrap(h)};
    if(!opensFiringLine(obs.lineReview,opt)||director.intentBlocked(opt,obs.now))return;
    const v=simulate(opt);
    const held=continuing&&gear===last.gear&&Math.abs(signed(last.heading-h))<3;
    if(!comparable(v)||v.gap<router.trackingKm+.06||v.minShip<2.1||
       v.beam>current.beam||v.near>Math.max(current.near+2,44)||v.peak>Math.max(.6,current.peak+.08)||
       v.end.speed<top*(gear===4?.48:.40)||v.dist>intent.sustained+radius&&v.sec===0||
       v.overlap>Math.max(current.overlap,held?last.overlap:0)+.15||
       v.stack>Math.max(current.stack,held?last.stack:0)+.25||v.sec+v.gun<.5)return;
    const clear=router.clearance(v.end);
    if(!continuing&&clear<=relief+.10)return;
    if(continuing&&clear<=Math.min(router.manoeuvreKm||.34,relief))return;
    if(!keepsFire(v))return;
    v.rank=.6*v.sec+.4*v.gun-v.cost+Math.min(1,(clear-relief)/radius)*.55+
      Math.min(1,v.gap/radius*.8)+Number(held)*.42;
    offers.push(v);
  }
  for(const h of candidates){
    if(seen.some(a=>Math.abs(signed(a-h))<3))continue;
    seen.push(h);
    evaluate(h,4);
  }
  if(continuing&&last.gear<4)evaluate(last.heading,last.gear);
  if(!offers.length&&!backing&&obs.combatProfile.solver==='secondary_surface'&&
     !obs.impacts?.size&&!current.beam&&current.sec<.35&&!current.stack){
    // Slower through the corner can be quicker to a new firing position.
    for(const h of seen)for(const g of [3,2])evaluate(h,g);
  }
  info.eligible=offers.length;
  for(const v of offers.sort((a,b)=>b.rank-a.rank).slice(0,4)){
    const n=director.navigationRollout(obs,v.combo,waypoint,null,true);
    if(!physical(n,base,info.goal))continue;
    // Check the same escape under a late input as well. A course that
    // only threads the mouth assuming instant controls cannot own the helm.
    const late=preview({...obs,applied:{...obs.applied,navigationWait:.5}},director,intent,router,v.combo,waypoint,samples);
    if(!comparable(late)||late.gap<router.trackingKm+.06||late.beam>current.beam||
      late.minShip<2.1||late.near>Math.max(45,current.near+2)||late.end.speed<top*(v.combo.gear===4?.45:.4)||!keepsFire(late)||
      router.clearance(late.end)<Math.min(router.manoeuvreKm||.34,relief))continue;
    const heading=v.combo.heading;
    director.attackLeg={battle:obs.battleId,id:focus.id,origin:continuing?last.origin:{x:own.x,n:own.n},
      heading,gear:v.combo.gear,now:obs.now,reason:info.goal,sector:{x:focus.x,n:focus.n},
      until:continuing?last.until:obs.now+intent.horizon,
      overlap:continuing?last.overlap:v.overlap,stack:continuing?last.stack:v.stack};
    Object.assign(info,{active:true,selected:summary(v),kept:!!continuing,reason:info.goal,
      continuationChecked:true,delayedClearanceKm:late.gap,
      destination:{x:v.end.x,n:v.end.n}});
    return v.combo;
  }
  if(backing)info.reason='sustain_protected_astern_fire';
  return null;
}

// A course on the far side of the stern has two approaches. Keep the
// direction established by a safe swing even when the preferred gun
// bearing crosses 180 degrees. Do not carry a steering command through
// an interruption. Both approaches must be swept again against the new state.
function returnTurn(obs,intent,prior){
  if(intent.reason!=='return_to_battery_range'||Math.abs(intent.subject.rel)<72)return null;
  const own=obs.own,applied=obs.applied||{};
  const bearingToTarget=signed(bearing(own,intent.subject.project)-own.h);
  const bodySign=Math.abs(own.yaw||0)>.45?Math.sign(own.yaw):
    Math.abs(own.rudder||0)>.25?Math.sign(own.rudder):Math.sign(applied.rudder||0);
  // A short counter-rudder to settle an angle is not a decision to
  // circumnavigate the group on the other side. Keep both arcs in play.
  const bias=(prior?.swing&&prior.direction)||bodySign||prior?.direction||Math.sign(bearingToTarget)||Math.sign(intent.subject.rel);
  const required=Math.abs(bearingToTarget);
  if(!bias||required<55)return null;
  // The first leg aims ahead of the rudder's residual swing. Addressing
  // the final bearing directly can order the opposite rudder mid-turn.
  const limit=clamp(required,65,110);
  return {direction:bias,heading:wrap(own.h+bias*limit),opposite:wrap(own.h-bias*limit),
    established:!!(bodySign||prior?.direction),required};
}
// Compare the completed turn, including the first useful closing leg.
// Across the stern, continuing on the established rudder can involve
// more than the unsigned shortest arc. Evaluate both directions over
// the same horizon. The nearer exposure and collision checks do not move.
function returnHorizon(own,intent,turn,forward){
  const {top,radius,helm,horizon}=intent;
  const rel=signed(bearing(own,intent.subject.project)-own.h);
  const sweep=turn.established&&rel*turn.direction<0?360-Math.abs(rel):Math.abs(rel);
  const speed=.5*(clamp(own.speed,top*.45,top*.85)+top*.8);
  const secondsPerRadius=radius/(speed*K);
  const toPosture=Math.max(0,sweep-forward)*rad;
  return Math.max(horizon,Math.min(45,helm+secondsPerRadius*(toPosture+1)));
}

function checkedRoute(router,own,proposals){
  for(const candidate of proposals){
    if(!candidate||!Number.isFinite(candidate.x+candidate.n)||distance(own,candidate)<.12)continue;
    const route=router.route(own,candidate);
    if(route?.reachable&&!route.clearanceRecovery&&route.points?.length)
      return {...route,aim:candidate};
  }
  return null;
}

// Estimate the two sides of one pursuit without knowing where the last
// opponent will turn. Test a straight line and symmetric yaw bounds.
// Never let an extrapolated position cross a headland.
function pursuitTracks(obs,e,horizon){
  const m=e.motionEstimate;
  if(!m?.speedIsMeasured||!Number.isFinite(m.eastKmPerSecond+m.northKmPerSecond))return null;
  const speed=Math.hypot(m.eastKmPerSecond,m.northKmPerSecond);
  if(!(speed>K*2&&speed<=K*(e.profile?.maxSpeed||45)))return null;
  const course=Math.atan2(m.eastKmPerSecond,m.northKmPerSecond);
  const rate=Math.min(3,e.profile?.maxTurn||2)*rad;
  const paths=[];
  for(const side of [0,-1,1]){
    let h=course,p={x:e.x,n:e.n};
    const track=[p];
    for(let t=1;t<=horizon+20;t++){
      const turn=side*Math.min(rate,Math.max(0,Math.PI/2-Math.abs(h-course)));
      const mid=h+turn/2;
      const next={x:p.x+speed*Math.sin(mid),n:p.n+speed*Math.cos(mid)};
      if(obs.waterGap(next)<speed*.5)break;
      h+=turn;p=next;track.push(p);
    }
    if(track.length<=horizon)return null;
    paths.push(track);
  }
  return paths;
}
function corridorScore(obs,v,tracks,model){
  const line=obs.lineOfFire,scope=obs.mainRangeKm;
  const guns=model.mounts.filter((m,k)=>obs.bank?.[k]?.available!==false);
  let worst=Infinity,mean=0,open=0;
  for(const track of tracks){
    let usable=0,through=0,count=0;
    for(let i=8;i<v.poses.length;i+=8){
      const [x,n,h]=v.poses[i],a={x,n,h},t=i/2,target=track[t];
      const d=distance(a,target);
      const end=track[Math.round(t+line.flightSeconds(d))];
      if(!end)continue;
      count++;
      if(d>scope||distance(a,end)>scope||!line.mainClear(a,end))continue;
      const rel=signed(bearing(a,end)-h);
      const fraction=guns.filter(m=>canBear(m,rel)).length/Math.max(guns.length,1);
      through++;
      usable+=fraction;
    }
    if(count<4)return null;
    const value=usable/count;
    worst=Math.min(worst,value);mean+=value;open+=through/count;
  }
  return {worst,mean:mean/tracks.length,open:open/tracks.length};
}

function chaseCorridor(obs,decision,director,router,waypoint){
  const line=obs.engagementLine,c=decision.combo,s=decision.strategy,own=obs.own;
  const previous=director.corridor;
  director.corridor=null;
  if(line?.account?.notConfirmedSunk!==1||line.account.currentlyVisible!==1||
     line.homeDefense?.returning||obs.combatProfile?.solver!=='secondary_surface'||
     !obs.lineOfFire?.flightSeconds||!obs.waterGap||!obs.secondaryRangeKnown||
     obs.terminalDestination||obs.terminalThreat||obs.grounded||own.obstructed||obs.torpedoViewTarget||
     interruptsManeuver(obs)||obs.impacts?.size||s.urgentContact||s.withholdMainForEmergency||
     s.engagementWindow?.converging||s.engagementWindow?.reserved||s.engagementWindow?.control||
     obs.openingDeparture?.active||!c||c.gear<2)return null;
  const live=obs.enemies.filter(visible);
  if(live.length!==1)return null;
  const foe=live[0],d=distance(own,foe),toward=bearing(own,foe);
  const motion=director.model.motion,radius=motion.turning_radius_km,top=motion.propulsion.max_forward;
  const sustained=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm);
  if(!(radius>0&&top>0&&sustained>0&&d<=obs.mainRangeKm&&d>sustained&&
       own.speed>=top*.35&&Math.abs(signed(toward-own.h))<70&&router.clearance(own)<=4*radius))return null;
  const reload=Math.max(...obs.bank.map(b=>b.reloadSeconds||0));
  const horizon=4*Math.ceil(clamp(reload+2*radius/(top*K)+obs.lineOfFire.flightSeconds(d),32,52)/4);
  const tracks=pursuitTracks(obs,foe,horizon);
  if(!tracks)return null;
  const intent={top,radius,horizon,subject:{enemy:foe,d},contacts:[{enemy:foe}],ships:live,sustained,inspectGuns:true};
  const samples=new Map();
  const assess=(b,a=obs)=>{
    const v=preview(a,director,intent,router,b,waypoint,samples);
    if(!v)return null;
    v.sight=corridorScore(obs,v,tracks,director.model);
    if(!v.sight)return null;
    v.rank=.55*v.sight.worst+.45*v.sight.mean+.22*v.sec+.12*clamp(v.gap/(radius*2))-v.cost;
    return v;
  };
  const ref=assess(c);
  if(!ref)return null;
  const bound=previous?.target===foe.id&&previous.battle===obs.battleId&&obs.now>=previous.at&&
    obs.now-previous.at<=1.2&&Math.abs(signed(previous.heading-toward))<=60;
  if(!bound&&ref.sight.open>.9&&ref.sight.worst>.66&&comparable(ref))return null;
  const bow=director.planner.salvoPostures?.bow||35;
  const options=[];
  const admission=v=>comparable(v)&&v.gap>=router.manoeuvreKm&&v.minShip>=Math.max(4,radius*2)&&
    v.gain>=Math.max(radius,ref.gain-radius)&&v.near<=Math.max(42,ref.near)&&
    v.beam<=ref.beam&&v.peak<=Math.max(.4,ref.peak)&&v.end.speed>=top*.45;
  for(const shift of [bow,-bow,bow+8,-bow-8,bow-6,6-bow]){
    const heading=wrap(toward+shift),side=-Math.sign(shift);
    if(Math.abs(signed(heading-own.h))>80)continue;
    const b={mode:'heading',heading,gear:4,target:c.target,side};
    if(!opensFiringLine(obs.lineReview,b)||director.intentBlocked(b,obs.now))continue;
    const v=assess(b);
    if(!admission(v))continue;
    const keep=bound&&previous.side===side;
    if(!keep&&(v.sight.open<ref.sight.open+.05||v.sight.mean<ref.sight.mean+.07||
        v.sight.worst<ref.sight.worst||v.rank<=ref.rank+.06))continue;
    if(keep&&(v.rank<ref.rank-.06||v.sight.mean<ref.sight.mean-.07))continue;
    v.kept=!!keep;
    options.push(v);
  }
  if(!options.length)return null;
  const base=director.navigationRollout(obs,c,waypoint,null,true);
  for(const q of options.sort((a,b)=>b.rank-a.rank).slice(0,2)){
    const path=director.navigationRollout(obs,q.combo,waypoint,null,true);
    if(!physical(path,base,'preserve_firing_corridor')||path.nearTorpedo||path.minClear<router.manoeuvreKm)continue;
    const late=assess(q.combo,{...obs,applied:{...obs.applied,navigationWait:Math.max(.5,obs.applied.navigationWait||0)}});
    if(!admission(late)||late.sight.mean<ref.sight.mean-.07)continue;
    director.corridor={at:obs.now,battle:obs.battleId,heading:q.combo.heading,side:q.combo.side,target:foe.id};
    s.engagementCourse={active:true,goal:'preserve_firing_corridor',reason:'preserve_firing_corridor',kept:q.kept,
      subject:foe.id,horizon,rangeKm:d,reference:summary(ref),selected:summary(q),
      priorCoverage:ref.sight,coverage:q.sight,delayedClearanceKm:late.gap,weaponReleaseAuthorized:false};
    return q.combo;
  }
  return null;
}

// A firing position behind the stern can be close in water distance
// but impossible to reach on a single constant heading. Compare an
// approach and a subsequent turn against the actual proposed transit.
// The plan owns no target. Only the current, revalidated leg is returned.
function roundHeadland(obs,decision,director,router,waypoint){
  const c=decision.combo,s=decision.strategy,own=obs.own,line=obs.engagementLine;
  const prior=director.around;
  director.around=null;
  if(!line?.blockedApproach||line.homeDefense?.returning||line.courseSubject||
     !obs.secondaryRangeKnown||obs.combatProfile?.solver!=='secondary_surface'||
     !obs.lineOfFire?.mainClear||!obs.lineOfFire?.secondaryClear||!c||obs.own.obstructed||obs.grounded||
     obs.terminalDestination||obs.terminalThreat||obs.torpedoViewTarget||interruptsManeuver(obs)||
     obs.executionFeedback?.collision||obs.executionFeedback?.ownConstraint?.collision||
     s.withholdMainForEmergency||s.urgentContact||s.crossfireCourse?.controlled||
     s.engagementWindow?.converging||s.engagementWindow?.reserved?.reason==='last_protected_exit'||
     s.openingDeparture?.active||obs.openingDeparture?.active||obs.impacts?.size)return null;
  const motion=director.model.motion,top=motion.propulsion.max_forward,radius=motion.turning_radius_km;
  const sustained=Math.min(obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm,obs.secondaryRangeKm);
  const enemy=obs.enemies.find(e=>visible(e)&&e.id===line.blockedApproach);
  if(!enemy||!Number.isFinite(radius+top+own.speed+sustained)||!(radius>0&&top>0&&sustained>0)||
     own.speed<top*.27||obs.lineOfFire.mainClear(own,enemy))return null;
  const d=distance(own,enemy),to=bearing(own,enemy),rel=signed(to-own.h);
  const ships=obs.enemies.filter(visible);
  if(d>sustained+3*radius||ships.some(e=>distance(e,own)<Math.max(6,sustained*.55)||
     distance(e,own)<=(obs.mainRangeKm||sustained)&&obs.lineOfFire.mainClear(own,e)))return null;
  const continuing=prior&&prior.id===enemy.id&&prior.battle===obs.battleId&&obs.now>=prior.now&&
    obs.now<prior.until&&obs.now-prior.now<1.5&&Math.abs(signed(to-prior.bearing))<45;
  if(!continuing&&(Math.abs(rel)<105||router.clearance(own)>radius*4))return null;
  const helm=1/Math.max(.01,motion.rudder_rate_per_second);
  const cruise=K*top,rate=cruise*.74/radius/rad;
  const horizon=clamp(helm+170/rate+10,36,50);
  const intent={subject:{enemy,d},radius,top,helm,ships,sustained,
    contacts:ships.map(enemy=>({enemy})),horizon:continuing?Math.max(20,prior.until-obs.now):horizon};
  const samples=new Map();
  const ref=preview(obs,director,intent,router,c,waypoint,samples);
  if(!ref||comparable(ref)&&ref.firstGun!==null&&ref.firstGun<=helm+4&&ref.gun>=.45&&ref.gain>0)return null;
  const step=(h,gear=4)=>({mode:'heading',heading:wrap(h),gear,target:c.target,side:c.side});
  const options=[];
  function usable(v){
    return comparable(v)&&v.gap>=(router.manoeuvreKm||v.margin)&&v.end.speed>top*.4&&
      v.beam===0&&v.near<=Math.max(45,ref.near)&&v.minShip>1.6&&v.peak<=Math.max(.55,ref.peak)&&
      v.stack<=ref.stack+.08&&v.overlap<=ref.overlap+.12&&v.dist<Math.max(d+.5,sustained+.1)&&v.away<.25;
  }
  function offer(first,next,keep=false){
    if(!opensFiringLine(obs.lineReview,first)||director.intentBlocked(first,obs.now))return;
    const v=preview(obs,director,intent,router,first,waypoint,samples,next);
    if(!usable(v))return;
    const fire=v.gun*1.1+v.sec,reference=ref.gun*1.1+ref.sec;
    // A transient window on the way out is not a reason to keep
    // turning into the back of the very island we intended to round.
    if(!v.lateGun&&!v.lateSide||!keep&&v.lateSpan<2)return;
    if(!keep&&comparable(ref)&&fire<reference+.10&&
       !(v.gain>ref.gain+.65&&v.gun>=ref.gun-.05&&v.sec>=ref.sec-.05))return;
    const reserve=Math.min(1,(v.gap-v.margin)/radius);
    const rank=fire+.45*v.lateGun+.28*v.lateSide+.2*clamp(v.gain,-2,2)+.14*reserve-v.cost+(keep?.20:0);
    options.push({v,first,next,rank,keep});
  }
  if(continuing){
    const remaining=prior.changeAt-obs.now;
    offer(step(remaining>0?prior.enter:prior.exit,remaining>0?prior.gear:4),
      remaining>0?{after:remaining,combo:step(prior.exit)}:null,true);
  }
  const stable=continuing&&options.length;
  if(!stable){
    // Replacing an expired trajectory never restarts its approach timer.
    // A new leg has to fit the turn time left by the current opening.
    const lead=continuing?Math.max(0,prior.changeAt-obs.now):
      clamp(Math.round(helm+radius/cruise*.8),6,16);
    const approach=bearing(own,travel(enemy,Math.min(horizon,24)));
    const angle=director.planner.salvoPostures?.bow||35;
    const swings=[approach,approach+angle,approach-angle];
    for(const h of swings)offer(step(h),null);
    if(lead>.5)for(const direction of [-1,1]){
      for(const adjust of [18,65]){
        const first=own.h+direction*adjust;
        for(const gear of [4,2]){
          for(const h of swings)offer(step(first,gear),{after:lead,combo:step(h)});
        }
      }
    }
  }
  if(!options.length)return null;
  const baseline=director.navigationRollout(obs,c,waypoint,null,true);
  for(const q of options.sort((a,b)=>b.rank-a.rank).slice(0,3)){
    const {v,first,next,keep}=q;
    const safe=director.navigationRollout(obs,first,waypoint,null,true);
    if(!physical(safe,baseline,'round_headland')||safe.nearTorpedo||safe.minClear<(router.manoeuvreKm||.34))continue;
    const delayed={...obs,applied:{...obs.applied,navigationWait:Math.max(.5,obs.applied.navigationWait||0)}};
    const lagged=preview(delayed,director,intent,router,first,waypoint,samples,
      next&&{after:next.after+.5,combo:next.combo});
    if(!usable(lagged)||!lagged.lateGun&&!lagged.lateSide||!keep&&lagged.lateSpan<2)continue;
    const changeAt=next?obs.now+next.after:obs.now;
    const exit=next?.combo.heading??first.heading;
    director.around={id:enemy.id,battle:obs.battleId,now:obs.now,bearing:to,enter:first.heading,gear:first.gear,
      exit,changeAt,until:continuing?prior.until:obs.now+horizon};
    s.engagementCourse={active:true,goal:'round_headland',reason:'round_headland',subject:enemy.id,
      kept:keep,horizon:intent.horizon,rangeKm:d,reference:summary(ref),selected:summary(v),turnTo:exit,
      turnIn:changeAt-obs.now,delayedClearanceKm:lagged.gap,weaponReleaseAuthorized:false};
    return first;
  }
  return null;
}

// A fresh turn through the stern needs a path back. Allow a temporary
// loss of range if the final part of the trajectory is closing fast enough
// to recover it over one more interval of the same length.
function futileReversal(v,ref,range,advance){
  return advance>90&&!v.continuation&&v.dist>range&&v.sec<=ref.sec&&
    v.gain+Math.max(0,v.finalRangeGain)<=0;
}

// A course number can stay almost constant while the ship is still
// opening the range. Compare the actual outlets, including rudder travel
// and acceleration, before applying hysteresis to either of them.
function recoveringExit(v,ref,intent,assessment=v?.arrivalReturn){
  if(!intent.detached||!assessment||!(assessment.advantage>0)||
     !(assessment.next.fire>=assessment.base.fire)||!comparable(v)||!comparable(ref)||
     !(ref.dist>intent.sustained)||ref.finalRangeGain>0||ref.lateSide>0||
     !(v.dist>intent.sustained&&v.end.speed>0&&v.closing&&v.away<.16)||
     !(v.gain>ref.gain+intent.radius&&v.finalRangeGain>0&&v.gain+v.finalRangeGain>=0))return false;
  // Still keep the present guns and a real firing opportunity on exit.
  return v.sec>=ref.sec&&v.gun>=ref.gun&&v.lateGun>=ref.lateGun&&v.lateGun>0;
}
// A turn can pay back the distance it cost after the end of the sweep.
// Count it only with a checked crossing and guns on the way out.
function closingExit(v,ref,intent){
  if(!v.timedTurn||!intent.detached||!comparable(v)||!v.closing||
     v.away>=.16||v.near>45||v.beam||v.stack||v.finalRangeGain<=0||
     v.end.speed<intent.top*.58||v.lateGun<.5||ref.lateSide>.15||
     v.gain<=ref.gain+intent.radius||ref.finalRangeGain>=0)return false;
  const tail=intent.horizon-Math.ceil(.65*intent.horizon/4)*4;
  const speed=v.finalRangeGain/Math.max(1,tail);
  return speed>0&&(Math.max(0,-v.gain)/speed<=intent.horizon||
    v.lateGun>ref.lateGun&&v.gun>ref.gun&&v.dist<intent.sustained+4*intent.radius);
}

// The three top final headings can all demand the same full helm
// throughout the execution window. If none is safe, spend one more
// review on the other quarter. Do not start a second withdrawal.
function returnOptions(ranked,turn,range){
  const checks=ranked.slice(0,3);
  if(!turn||!checks.length)return checks;
  const opposite=ranked.find(v=>v.direction&&!checks.some(c=>c.direction===v.direction)&&
     (v.gain>0 || v.dist<=range&&v.lateSide>.15 || v.closing&&v.away<.16&&
      v.gain+v.finalRangeGain>=0));
  if(opposite)checks.push(opposite);
  return checks;
}

// Compute the exposure of the same observed rays on the whole proposed
// return. A remote salvo cannot freeze navigation; a displaced crossing
// cannot trade a new near hit for a better end point.
function incomingPass(impacts,poses,hull){
  if(!impacts?.size)return null;
  const rows=[];
  let peak=0;
  for(const [i,shells] of impacts){
    if(!Number.isInteger(i)||i<=0||!poses[i]||!shells?.length)return null;
    const [x,n,h]=poses[i];
    for(const shell of shells){
      if(![shell?.x,shell?.n,shell?.ux,shell?.un].every(Number.isFinite)||
          Math.abs(Math.hypot(shell.ux,shell.un)-1)>.001)return null;
      const risk=impactExposure([shell],{x,n,h},hull);
      const exposed=axis(Math.atan2(shell.ux,shell.un)/rad-h)*risk;
      rows.push({risk,exposed});
      peak=Math.max(peak,exposed);
    }
  }
  return {rows,peak};
}
function passesIncoming(base,next){
  // A reduction from one exposed impact to a less exposed one is a
  // real gain even when neither path can get the angle below 45 degrees.
  if(!base||!next||base.rows.length!==next.rows.length||next.peak>base.peak+.1)return false;
  return next.rows.every((r,i)=>r.risk<=base.rows[i].risk+.001&&r.exposed<=base.rows[i].exposed+.1);
}

// Compare keeping a working quarter against committing to a full return.
// Credits are firing opportunities over the same forecast, never HP or
// a hypothetical sinking. The second contact contributes only as a backup.
function productiveQuarter(v,ref,intent){
  if(v.recover&&(v.near>Math.max(40,ref.near)||v.peak>Math.max(.35,ref.peak)||v.beam||
     v.stack||v.overlap>ref.overlap+.06||v.minShip<2*intent.radius+6||v.sec<=ref.sec+.05))return false;
  if(!comparable(v)||v.end.speed<intent.top*(v.recover?.32:.4)||v.beam>ref.beam||
     v.near>Math.max(45,ref.near)||v.overlap>ref.overlap+.10||v.stack>ref.stack+.1||
     v.peak>Math.max(.38,ref.peak+.06)||v.cost>ref.cost+.24||
     v.gun<ref.gun-(v.recover?.2:.06)||v.sec<ref.sec-.05)return false;
  if(v.dist>intent.sustained&&v.gain<0&&v.lateSide<.15&&!(v.recover&&v.sec>ref.sec+.075))return false;
  const more=v.sec-ref.sec+.5*(v.lateSide-ref.lateSide);
  const support=intent.link?v.backup-ref.backup+.5*(v.lateBackup-ref.lateBackup):0;
  return (more>(v.recover?.075:.12)||support>.18||v.lateSide>.35&&v.gun>ref.gun+.25)&&
    v.gain>=ref.gain-.1*intent.radius;
}

// The trailing ship can slow down while another target still has the
// main battery. Compare their radial progress independently of the target
// being fired on. A low-power leg is available only as part of a checked
// powered exit; its original recovery deadline cannot slide on replans.
function sternPaceUntil(obs,strategy,intent,reference,prior){
  const {own}=obs,{radius,top,sustained,subject,contacts}=intent;
  if(Math.abs(subject.rel)<120||obs.destroyerScreen?.length||obs.impacts?.size||
     strategy.gearFloor!==2||strategy.gearFloorReason||reference.sec>=.85||
     !Number.isFinite(obs.now)||!(radius>0&&top>0))return null;
  const fading=contacts.some(c=>c.inRange&&Math.abs(c.rel)>=115&&c.enemy.motionEstimate?.speedIsMeasured&&
    distance(own,c.project)<c.d&&c.future>sustained&&c.d>=sustained-2*radius);
  if(!fading)return null;
  if(Number.isFinite(prior?.recoverAt))return prior.recoverAt>obs.now?prior.recoverAt:null;
  if(own.speed<top*.4)return null;
  return obs.now+Math.ceil((intent.helm+radius/(top*K))*2)*.5;
}

// Buy time on the next firing line by changing radial speed before the
// current contact disappears. Compare the same command with and without a
// short speed change. The old guns, all threats and the home defence order
// remain live; a prediction alone can neither turn us away nor change aim.
function transitionCourse(obs,decision,director,router,waypoint){
  const {own,engagementLine:line}=obs,{strategy:s,combo:c}=decision;
  const previous=director.paceLeg;
  if(previous&&(previous.battle!==obs.battleId||previous.at>obs.now||previous.release+previous.rebuild<=obs.now))
    director.paceLeg=null;
  if(obs.combatProfile?.solver!=='secondary_surface'||!line||!obs.secondaryRangeKnown||
     !obs.lineOfFire?.secondaryClear||!obs.lineOfFire.mainClear||!c?.target||
     !['track','heading'].includes(c.mode)||c.gear<1||c.reloadHull||line.homeDefense?.returning||
     !Number.isFinite(obs.now)||obs.terminalDestination||obs.terminalThreat||obs.torpedoViewTarget||
     own.obstructed||obs.grounded||interruptsManeuver(obs)||s.urgentContact||s.withholdMainForEmergency||
     s.crossfireCourse?.controlled||s.engagementWindow?.converging||s.engagementWindow?.reserved||
     s.openingDeparture?.active||obs.openingDeparture?.active||obs.executionFeedback?.collision||
     obs.executionFeedback?.ownConstraint?.collision)return null;
  const plan=line.nextEngagement,seen=obs.enemies.filter(visible);
  const shooter=seen.find(e=>e.id===c.target);
  if(!shooter||obs.lineReview?.get(c.target)?.blocked)return null;
  const single=line.account?.notConfirmedSunk===1&&seen.length===1;
  const transfer=plan?.phase==='prepare'&&plan.from===c.target&&plan.direct;
  if(!single&&!transfer)return null;
  const next=transfer?seen.find(e=>e.id===plan.to):shooter;
  const r=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||Infinity);
  const {motion}=director.model,top=motion.propulsion.max_forward,radius=motion.turning_radius_km;
  const helm=1/motion.rudder_rate_per_second;
  if(!next||!(r>0&&top>0&&radius>0&&helm>0)||!next.motionEstimate?.speedIsMeasured)return null;
  const rel=signed(bearing(own,next)-own.h),d=distance(own,next);
  const last=director.paceLeg;
  const prior=last&&last.from===c.target&&last.to===next.id?last:null;
  if(prior&&obs.now>=prior.release)return null;
  const halfPeriod=helm+radius/(top*K);
  const reload=Math.max(0,...(obs.bank||[]).filter(x=>x.available!==false).map(x=>x.reloadSeconds||0));
  const horizon=clamp(transfer?halfPeriod*2+plan.seconds:Math.max(halfPeriod*3,2*reload+helm),24,58);
  const contact=fireContact(obs,next,horizon,r);
  if(!contact.sight||Math.abs(rel)<105||d>r+radius||d<r*.55||
     contact.future<=d+.2||!prior&&contact.future<r-.8*radius)return null;
  const gear=transfer?2:1;
  if(gear===1&&(s.gearFloor!==2||s.gearFloorReason||Math.abs(rel)<120||
     obs.destroyerScreen?.length||obs.impacts?.size||distance(own,shooter)<Math.max(6,2*radius+4)||
     !prior&&own.speed<top*.40))return null;
  if(gear===2&&(c.gear<2||s.gearFloor>2||(!prior&&c.gear===2)))return null;
  if(!transfer&&!prior&&obs.bank?.some(g=>g.available!==false&&g.readyAt<obs.now+halfPeriod))return null;
  const release=prior?.release??obs.now+Math.min(halfPeriod,transfer?Math.max(helm,plan.seconds+helm):halfPeriod);
  const baseSpeed=Math.max(2,c.gear);
  const resume={...c,gear:baseSpeed};
  const pace={...c,gear};
  const restart={after:release-obs.now,combo:resume};
  const transition=transfer?plan:{from:next.id,to:next.id,seconds:0};
  const intent={contacts:seen.map(enemy=>({enemy})),ships:seen,subject:contact,transition,
    horizon,top,radius,helm,sustained:r,inspectGuns:true};
  const samples=new Map();
  const ref=preview(obs,director,intent,router,resume,waypoint,samples);
  const candidate=preview(obs,director,intent,router,pace,waypoint,samples,restart);
  if(!ref||!candidate)return null;
  const audit=s.continuity={from:transition.from,to:next.id,active:false,stage:transfer?'before_removal':'last_contact',
    rangeKm:d,horizon,release,gear,expected:transition.seconds,reference:ref.linkedFire,proposed:candidate.linkedFire,
    weaponReleaseAuthorized:false};
  const fail=reason=>{audit.held=reason;return null;};
  // The original threat is never assumed sunk, even after its estimated
  // finish. Check the retained firing lane if it outlives the estimate.
  const acceptable=v=>comparable(v)&&v.gap>=router.manoeuvreKm&&v.beam<=ref.beam&&
      v.near<=Math.max(ref.near+1,44)&&v.stack<=ref.stack+.06&&v.overlap<=ref.overlap+.06&&
      v.peak<=Math.max(.36,ref.peak+.035)&&v.cost<=ref.cost+.13&&v.gun>=ref.gun-.05&&
      v.currentFire>=ref.currentFire-.055&&v.end.speed>=top*.34&&
      v.minShip>=Math.min(ref.minShip-.05,2*radius+3);
  if(!acceptable(candidate))return fail('defence_or_current_fire');
  const useful=candidate.linkedFire>ref.linkedFire+.035||
    candidate.nextFire>=ref.nextFire&&candidate.dist<=ref.dist-.25*radius&&candidate.dist<=r+radius;
  if(!useful&&(!prior||candidate.linkedFire<ref.linkedFire-.01))return fail('no_extension');
  const now=director.navigationRollout(obs,resume,waypoint,null,true);
  const check=director.navigationRollout(obs,pace,waypoint,null,true,restart);
  if(physicalHold(check,now,'linked_fire')||check.nearTorpedo||check.minClear<router.manoeuvreKm||
    check.armedOverlap>now.armedOverlap||check.rangedExposure>now.rangedExposure+.02)return fail('short_safety');
  const window=batteryWindow(obs,director.model,shooter,ref.poses.slice(0,33));
  const flight=obs.impacts?.size?incomingPass(obs.impacts,ref.poses,director.planner.torpedoHull):null;
  if(obs.impacts?.size&&!flight)return fail('unknown_incoming');
  const releaseSafe=v=>retainsWindow(window,batteryWindow(obs,director.model,shooter,v.poses.slice(0,33)))&&
    (!flight||passesIncoming(flight,incomingPass(obs.impacts,v.poses,director.planner.torpedoHull)));
  if(!releaseSafe(candidate))return fail('imminent_shot');
  const late=preview({...obs,applied:{...obs.applied,navigationWait:Math.max(.5,obs.applied.navigationWait||0)}},
    director,intent,router,pace,waypoint,samples,restart);
  if(!late||!acceptable(late)||!releaseSafe(late))return fail('late_response');
  if(gear===1){
    s.gearFloor=1;s.gearFloorReason='measured_pursuer_with_checked_exit';
  }
  director.paceLeg={from:c.target,to:next.id,release,at:obs.now,rebuild:halfPeriod,battle:obs.battleId};
  audit.active=true;
  s.engagementCourse={active:true,subject:next.id,goal:'retain_contact_through_reload',
    reason:transfer?'prepare_next_engagement':'pace_departing_contact',horizon,
    reference:summary(ref),selected:summary(candidate),continuity:audit,
    resume:{after:restart.after,gear:resume.gear},delayedClearanceKm:late.gap,weaponReleaseAuthorized:false};
  return pace;
}

// Keep an exit before a crossing becomes unavoidable. A productive
// target in front is not proof that the water beyond it is usable.
// A retained leg is only an approach direction. It is not a target,
// input permit or a timer granting a stale turn on a changed battlefield.
function shapeApproach(obs,decision,director,router,waypoint){
  const {strategy:s,combo:c}=decision,own=obs.own;
  const previous=director.approachLeg;
  director.approachLeg=null;
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.battleId||!obs.salvoReview||
      !obs.engagementLine||!obs.secondaryRangeKnown||!obs.incomingAtImpact||
      !obs.lineOfFire?.mainClear||!obs.lineOfFire?.secondaryClear||!obs.bank?.length||
      !c?.target||!['track','heading'].includes(c.mode)||!(c.gear>0)||c.reloadHull||
      obs.terminalDestination||obs.terminalThreat||obs.engagementLine.homeDefense?.returning||
      s.urgentContact||s.crossfireCourse?.controlled||s.withholdMainForEmergency||
      s.engagementWindow?.reserved?.reason==='last_protected_exit'||s.openingDeparture?.active||
      obs.torpedoViewTarget||obs.evasionCommitted||obs.grounded||own.obstructed||
      interruptsManeuver(obs)||
      obs.lastSeenBattleships?.length||obs.executionFeedback?.collision||obs.executionFeedback?.ownConstraint?.collision||
      !(router.trackingKm>0&&own.speed>0))return null;
  const contact=obs.enemies.filter(visible),victim=contact.find(e=>e.id===c.target);
  if(!victim||obs.lineReview?.get(c.target)?.blocked)return null;
  const model=director.model,top=model.motion.propulsion.max_forward,radius=model.motion.turning_radius_km;
  const helm=1/model.motion.rudder_rate_per_second;
  const r=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm);
  if(!(r>0&&radius>0&&top>0&&helm>0&&Number.isFinite(helm)))return null;
  const horizon=4*Math.ceil(clamp(helm+2.4*radius/(top*K*.7),24,40)/4);
  if(!clearForTurn(obs,director.planner.torpedoHull,horizon))return null;
  const plan=prepareExchange(obs,director.planner.torpedoHull,horizon);
  if(!plan||plan.sources.length<2)return null;
  const contacts=contact.map(e=>fireContact(obs,e,horizon,r));
  const subject=contacts.find(q=>q.enemy===victim);
  // Attack planning cannot take away an active withdrawal or a
  // measured, timed turn back to the battle.
  if(Math.abs(subject.rel)>=90||subject.d>r+3*radius||subject.d<2*radius+.65||
      contacts.some(q=>q.d<2*radius+.65)||s.engagementWindow?.returnDue)return null;
  const relevant=plan.sources.filter(q=>q.c.d<=r+4*radius);
  if(relevant.length<2)return null;
  // A convoy on a common bearing does not form an enclosing line.
  const lane=relevant.map(q=>[bearing(own,q.e),bearing(travel(own,horizon),travel(q.e,horizon))]);
  if(!lane.some((a,i)=>lane.slice(0,i).some(b=>
      axis(a[0]-b[0])>FOCUS_SPREAD_DEG||axis(a[1]-b[1])>FOCUS_SPREAD_DEG)))return null;
  const prior=previous&&previous.battle===obs.battleId&&obs.now>previous.at&&obs.now-previous.at<=1.5&&
    obs.now<previous.until&&previous.sources.some(k=>relevant.some(t=>t.e.id===k))?previous:null;
  const intent={top,radius,helm,horizon,sustained:r,subject,contacts,ships:contact,inspectGuns:true,exchange:plan};
  const samples=new Map();
  const simulate=(combo,delay=0)=>preview(delay?{...obs,applied:{...obs.applied,
       navigationWait:Math.max(delay,obs.applied.navigationWait||0)}}:obs,director,intent,router,combo,waypoint,samples);
  const reference=simulate(c);
  if(!comparable(reference))return null;
  const info=s.formationWindow={horizon,subject:c.target,originalGear:c.gear,proposed:0,checked:0,
    relevant:relevant.map(x=>x.e.id),held:!!prior,rejected:{},weaponReleaseAuthorized:false};
  const diagnose=v=>firingWindows(plan,v.states,radius,helm);
  const clock=diagnose(reference);
  const brief=z=>({value:z.value,peak:z.peak,high:z.high,dual:z.dual,first:z.firstConflict,
    trapped:z.trapped,squeeze:z.squeeze,exposed:z.lines.reduce((n,a)=>n+a.critical,0)});
  if(!clock)return null;
  const baseline=info.before=brief(clock);
  // Launch times and actual arrival positions drive admission, never
  // battle count or a fixed distance from the nearest ship.
  // A non-overlapping pair now can still close our only exit by the
  // following reload. Compare earlier turns while there is way on the
  // hull, accounting for the shadow and effective clocks of both wings.
  const forming=!clock.trapped&&!clock.dual&&s.mode==='prevent_intervention'&&
    (reference.overlap>=.13||reference.stack>0)&&clock.lines.filter(x=>x.peak>0).length>=2;
  if(!prior&&!clock.trapped&&!clock.dual&&!forming){info.reason='open_exit';return null;}
  if(forming)info.forming=true;
  const base=director.navigationRollout(obs,c,waypoint,null,true);
  const window=path=>batteryWindow(obs,model,victim,path.poses.slice(0,33));
  const bank=window(reference);
  const arrivals=path=>incomingPass(obs.impacts,path.poses,director.planner.torpedoHull);
  const incoming=arrivals(reference);
  if(!bank||obs.impacts?.size&&!incoming)return null;
  const choices=[];
  function offer(h,g,hold=false){
    if(!Number.isFinite(h)||g<1||g>4)return;
    h=wrap(h);
    if(choices.some(a=>a.gear===g&&Math.abs(signed(a.heading-h))<3))return;
    choices.push({mode:'heading',target:c.target,side:c.side,heading:h,gear:g,hold});
  }
  if(prior)offer(prior.heading,prior.gear,true);
  const posture=director.planner.salvoPostures?.bow||35;
  const closing=wrap(subject.bearing-c.side*posture);
  const head=headingOf(own,c,victim);
  const toward=wrap(bearing(own,subject.project));
  // Include the two shoulders and the protected course that preserves
  // pressure while the forward enemy continues toward our position.
  for(const h of [head,own.h,closing,toward-posture,toward+posture]){
    if(Math.abs(signed(h-own.h))>85)continue;
    for(const g of [2,3,4])offer(h,g);
  }
  const suspects=[];
  const decline=k=>{info.rejected[k]=(info.rejected[k]||0)+1;return false;};
  const viable=(v,stem)=>{
    if(!comparable(v))return decline(courseLimit(v));
    if(v.minShip<Math.min(stem.minShip,radius*2+.65)||v.end.speed<Math.min(stem.end.speed,.46*top))return decline('space');
    if(v.first==null&&stem.first!=null||v.first>stem.first+4&&stem.first!=null||
       v.gun<stem.gun-.08||v.sec<stem.sec-.06||v.lateSide<stem.lateSide-.10||
       v.dist>Math.max(r-radius*.4,stem.dist)&&v.gain<stem.gain)return decline('station');
    return true;
  };
  const compare=(a,b)=>{
    if(!b||b.dual>a.dual||b.peak>a.peak||b.high>a.high||b.total>a.total||
       b.trapped>a.trapped||b.squeeze>a.squeeze||b.maximum>a.maximum)return false;
    if(b.lines.some((p,i)=>p.stalled>a.lines[i].stalled||
       p.aimed&&p.critical>a.lines[i].critical))return false;
    return brief(b).exposed<=brief(a).exposed;
  };
  for(const {hold,...combo} of choices){
    if(director.intentBlocked?.(combo,obs.now)||!opensFiringLine(obs.lineReview,combo))continue;
    info.proposed++;
    const v=simulate(combo);
    if(!viable(v,reference))continue;
    const b=diagnose(v);
    if(!compare(clock,b)){decline('arrival');continue;}
    const gain=clock.value-b.value;
    const improvesFlank=forming&&v.overlap<reference.overlap&&v.stack<=reference.stack&&
      v.gap>=router.trackingKm&&b.peak<clock.peak&&b.high<=clock.high;
    if(!hold&&(!improvesFlank&&b.dual>=clock.dual&&b.trapped>=clock.trapped&&b.squeeze>=clock.squeeze||
       gain<.04*clock.value)){decline('minor');continue;}
    if(!retainsWindow(bank,window(v))||incoming&&!passesIncoming(incoming,arrivals(v))){decline('gun');continue;}
    const benefit=gain+1.3*(v.sec-reference.sec)+.6*(v.gun-reference.gun)
        +.3*(v.lateSide-reference.lateSide)-.035*Math.abs(combo.gear-obs.applied.gear)
        -.09*Math.abs(signed(combo.heading-own.h))/45;
    if(benefit<=0&&!hold){decline('cost');continue;}
    suspects.push({combo,v,b,hold,benefit:benefit+(hold?.12:0)});
  }
  let delayed,lateRisk,lateGun,lateHit;
  for(const x of suspects.sort((a,b)=>b.benefit-a.benefit).slice(0,3)){
    const {combo,v,b,hold}=x;
    info.checked++;
    const path=director.navigationRollout(obs,combo,waypoint,null,true);
    if(physicalHold(path,base,'isolate_flank')||path.nearTorpedo||path.minClear<router.trackingKm){decline('clearance');continue;}
    if(!delayed){
      delayed=simulate(c,Math.max(.5,obs.controlLag||0));
      if(!comparable(delayed)||!(lateRisk=diagnose(delayed)))break;
      lateGun=window(delayed);lateHit=arrivals(delayed);
    }
    const late=simulate(combo,Math.max(.5,obs.controlLag||0));
    if(!viable(late,delayed)||!compare(lateRisk,diagnose(late))||
       !retainsWindow(lateGun,window(late))||obs.impacts?.size&&!passesIncoming(lateHit,arrivals(late))){
      decline('delayed');continue;
    }
    const release=hold?prior.until:obs.now+Math.min(horizon/2,helm+radius/(top*K));
    director.approachLeg={battle:obs.battleId,at:obs.now,until:release,heading:combo.heading,
      gear:combo.gear,sources:info.relevant};
    info.after=brief(b);info.reason='retain_fire_lane';info.retained=hold;
    s.engagementCourse={active:true,goal:'isolate_flank',reason:info.reason,subject:c.target,
      horizon,reference:summary(reference),selected:summary(v),shotWindows:info,weaponReleaseAuthorized:false};
    return combo;
  }
  info.reason='keep_approach';
  return null;
}

// A loaded group may need the present angle for one more observation.
// Releasing the rudder can retain that shot without commanding a new
// swing away from the chosen outlet. No turn clock is renewed here.
function coastForBattery(obs,director,router,waypoint,base,target,turn){
  const p=director.planner,own=obs.own,c=obs.applied;
  if(!turn?.established||!target||!p.releaseSwing||!p.command||!c||!(c.gear>0&&own.speed>0)||
     obs.impacts?.size||obs.otherGunfire?.size||obs.torpedoViewTarget||interruptsManeuver(obs)||
     unresolvedNearby(obs))return null;
  const desired=p.command(own,obs.enemies,base,obs.now,c);
  if(!(desired.rudder*turn.direction<0))return null;
  const swing=p.releaseSwing(own,base.gear,c.rudder,c.navigationWait||0,0,new Map(),c.gear);
  const hold={mode:'heading',heading:wrap(own.h+swing.turned),gear:base.gear,side:base.side,target:base.target};
  if(!Number.isFinite(hold.heading)||director.intentBlocked?.(hold,obs.now)||
     p.command(own,obs.enemies,hold,obs.now,c).rudder!==0)return null;
  for(const delay of [0,Math.max(.5,obs.controlLag||0)]){
    const look=q=>director.navigationRollout(obs,q,waypoint,null,true,null,null,{points:[],delay});
    const ref=look(base),next=look(hold);
    if(!physical(next,ref,'return_to_battery_range')||next.minClear<router.trackingKm||
       next.nearTorpedo>ref.nearTorpedo||next.armedOverlap>ref.armedOverlap||
       next.points?.length!==33||ref.points?.length!==33||
       signed(next.terminalHeading-ref.terminalHeading)*turn.direction<0)return null;
    // Do not rule out a coast because an unrelated battery went dark.
    // Test the moving receiver against each still plausible water track.
    if(obs.lastSeenBattleships?.length&&next.points.some((ship,i)=>
        possibleBeam(ship,obs.lastSeenBattleships,i*.5,obs.lineOfFire)))return null;
    const bank=q=>batteryWindow(obs,director.model,target,q.points.map(x=>[x.x,x.n,x.h]));
    const before=bank(ref);
    if(!before||before.first===null||!retainsWindow(before,bank(next)))return null;
  }
  return hold;
}

function reviewCourse(obs,decision,director,router,waypoint){
  const last=director.attackLeg;
  director.attackLeg=null;
  // Only remember an azimuth preference, not the old decision, when the
  // first turn is temporarily stopped by a shot or a torpedo wave.
  const hint=director.turnHint;
  if(hint&&(hint.battle!==obs.battleId||obs.now<hint.at||obs.now>hint.until||
     obs.own.obstructed||obs.grounded))director.turnHint=null;
  if(!router?.field?.capsule||!director.planner.advance||!director.navigationRollout||
      director.clearanceRecovery||director.shoreRelease?.active?.length||
      decision.strategy.crossfireCourse?.controlled||decision.combo.mode==='escape'||
      Number.isInteger(decision.combo.releaseRudder))return null;
  // terrainBreak concerns the new gun target's proposal, not the
  // independently simulated exit inherited from the last accepted leg.
  if(decision.strategy.terrainBreak?.due&&last?.reason!=='regain_sea_room')return null;
  const exit=pocketExit(obs,decision,director,router,waypoint,last);
  if(exit)return exit;
  if(decision.strategy.engagementCourse?.reason==='sustain_protected_astern_fire')return null;
  // A short defensive interruption keeps the selected outlet, never a stale order.
  if(last?.reason==='regain_sea_room'&&obs.now<last.until&&obs.now>=last.now&&last.battle===obs.battleId&&
     distance(last.origin,obs.own)<3*director.model.motion.turning_radius_km&&
     router.clearance(obs.own)<1.65*director.model.motion.turning_radius_km)director.attackLeg=last;
  if(decision.strategy.terrainBreak?.due)return null;
  const paceOrder=transitionCourse(obs,decision,director,router,waypoint);
  if(paceOrder)return paceOrder;
  const screened=shapeApproach(obs,decision,director,router,waypoint);
  if(screened)return screened;
  const approach=chaseCorridor(obs,decision,director,router,waypoint);
  if(approach)return approach;
  const turnIn=roundHeadland(obs,decision,director,router,waypoint);
  if(turnIn)return turnIn;
  const checkedRays=obs.combatProfile?.solver==='secondary_surface'&&obs.impacts?.size>0&&
    !!(last?.reason==='return_to_battery_range'||director.turnHint||obs.engagementLine?.nextEngagement||
       decision.strategy.engagementWindow?.returnDue);
  const swing=director.turnHint?.swing?director.turnHint:null;
  const intent=needCourse(obs,decision,director.model,swing||last,checkedRays);
  if(!intent)return null;
  const {subject,reason,top,radius,sustained}=intent;
  const own=obs.own,id=subject.enemy.id,combo=decision.combo;
  const chosen=intent.ships.find(e=>e.id===combo.target);
  const prior=last&&last.reason!=='regain_sea_room'&&last.battle===obs.battleId&&last.now<=obs.now&&
    (id===last.id||distance(subject.enemy,last.sector)<radius*3)?last:null;
  const momentum=director.turnHint;
  const sameArc=momentum&&Math.abs(signed(momentum.bearing-subject.bearing))<=45;
  const closeArc=(intent.detached||intent.fading||intent.underway)&&swing&&
    (swing.id===id||Math.abs(signed(swing.bearing-subject.bearing))<75);
  const turn=returnTurn(obs,intent,closeArc?swing:prior||(sameArc?momentum:null));
  if(turn)intent.horizon=returnHorizon(own,intent,turn,director.planner.salvoPostures?.bow||35);
  const returning=reason==='return_to_battery_range'&&obs.combatProfile?.solver==='secondary_surface';
  const acrossStern=returning&&intent.detached&&turn&&(Math.abs(subject.rel)>95||closeArc);
  if(acrossStern){
    // Include the first powered pursuit leg, not just the cross-over.
    // The target may still be farther away at the end of the turn.
    const closingLeg=radius/(top*K)+intent.helm;
    intent.horizon=Math.min(64,Math.ceil((intent.horizon+closingLeg)/2)*2);
  }
  if(checkedRays&&!returning)return null;
  intent.inspectGuns=returning;
  if(returning&&turn&&router.trackingKm>0&&clearForTurn(obs,director.planner.torpedoHull,intent.horizon)){
    if(!obs.lastSeenBattleships?.length)
      intent.exchange=prepareExchange(obs,director.planner.torpedoHull,intent.horizon,false,intent.detached);
    intent.maneuver=returnAssessment(obs,director.planner.torpedoHull);
  }
  const samples=new Map(),simulate=c=>preview(obs,director,intent,router,c,waypoint,samples);
  const ref=simulate(combo);
  if(!ref)return null;
  const forecast=decision.strategy.engagementCourse={active:false,goal:reason,subject:id,horizon:intent.horizon,
    rangeKm:subject.d,straightKm:subject.future,reference:summary(ref),weaponReleaseAuthorized:false};
  const flight=checkedRays?incomingPass(obs.impacts,ref.poses,director.planner.torpedoHull):null;
  if(checkedRays&&!flight){forecast.reason='unknown_incoming_path';return null;}
  if(flight)forecast.incomingPeak=flight.peak;
  const aiming=headingOf(own,combo,chosen);
  if(!intent.link&&reason==='return_to_battery_range'&&productiveIntercept(ref,intent)){
    forecast.reason='productive_intercept';return null;
  }
  if(reason==='return_to_battery_range'&&comparable(ref)&&ref.away<.08&&
    ref.gain>.15&&combo.gear>=3&&ref.near<=45&&ref.stack===0&&ref.overlap<.20){
    forecast.reason='already_closing';return null;
  }
  if(reason==='isolate_flank'&&ref.stack===0&&ref.overlap<.13&&ref.peak<.45){
    forecast.reason='already_on_flank';return null;
  }
  if(reason==='open_secondary_route'&&ref.first!=null&&ref.first<=intent.horizon*.5){
    forecast.reason='already_opening';return null;
  }
  let exitPoint=null;
  if(reason==='open_secondary_route'){
    const old=director.secondaryWaypoint;
    const keep=old?.target===id&&distance(own,old.point)>radius*.4&&
      distance(old.point,subject.enemy)<sustained&&obs.lineOfFire.mainClear(old.point,subject.enemy)&&
      obs.lineOfFire.secondaryClear(old.point,subject.enemy)&&router.route(own,old.point).reachable;
    const found=keep?old:firingPosition(own,subject.enemy,router,obs.lineOfFire,sustained,{
      model:director.model,requireSecondary:true,
      forecast:{positionAt:t=>travel(subject.enemy,t)}});
    if(found?.secondary){
      director.secondaryWaypoint={...found,target:id};
      exitPoint=found.point;
      forecast.firingPosition={...exitPoint,path:found.path};
    }else director.secondaryWaypoint=null;
  }else director.secondaryWaypoint=null;
  // Canada 441: the contact's extrapolated centre was not reachable,
  // but an independently checked firing position on this side was.
  const path=checkedRoute(router,own,[exitPoint,subject.project,subject.enemy,waypoint]);
  if(!path){
    forecast.reason='water_route_unavailable';return null;
  }
  // Approach a corridor on either side of the group, without transferring
  // a route's endpoint to a weapon or steering into an occupied island.
  const course=bearing(own,path.points[0]),line=bearing(own,path.aim);
  if(turn)forecast.turn=turn;
  const forward=director.planner.salvoPostures?.bow||35;
  const thinning=returning&&intent.fading&&ref.gain<0&&ref.away>.15&&
    (ref.lateOutput<ref.output||ref.dist>sustained-radius);
  const linkOnly=intent.link&&intent.working&&!thinning&&ref.dist<=sustained&&ref.lateSide>.15;
  if(thinning)forecast.leavingStation=true;
  const expected=returning&&chosen?batteryWindow(obs,director.model,chosen,ref.poses.slice(0,33)):null;
  const pace=returning&&turn&&subject.sight&&subject.d<=sustained+radius&&
    (intent.link||ref.dist>sustained||ref.lateSide<.2)&&!obs.destroyerScreen?.some(e=>!e.openingStern);
  if(pace)forecast.nextContact=true;
  const recoverAt=pace?sternPaceUntil(obs,decision.strategy,intent,ref,prior):null;
  const wishes=[],options=[];
  const waterToward=exitPoint&&path.points[0];
  const progress=v=>waterToward?distance(own,waterToward)-distance(v.end,waterToward):0;
  ref.waterGain=progress(ref);
  function add(h,g=4,continueLeg=false,quarter=false){
    const floor=quarter&&recoverAt!=null?1:Math.max(2,decision.strategy.gearFloor||0);
    if(!Number.isFinite(h)||g<floor)return;
    h=wrap(h);
    const match=wishes.find(w=>w.g===g&&Math.abs(signed(w.h-h))<3);
    if(match){match.quarter||=quarter;return;}
    wishes.push({h,g,continueLeg,quarter});
  }
  if(prior)add(prior.heading,prior.gear,true,pace&&prior.quarter);
  if(pace){
    const side=Math.sign(subject.rel),aft=director.planner.salvoPostures.stern;
    const heading=wrap(line-side*aft);
    // A smaller radial velocity can be obtained with a course change,
    // a change of power, or both. Evaluate them before the circle is lost.
    for(const gear of [2,3,4]){
      add(heading,gear,false,true);
      add(own.h,gear,false,true);
    }
    add(bearing(own,subject.enemy)-side*aft,2,false,true);
    if(recoverAt!=null){
      add(heading,1,false,true);
      add(bearing(own,subject.enemy)-side*aft,1,false,true);
      add(own.h,1,false,true);
    }
    if(intent.link)for(const h of [own.h-10,own.h+10])add(h,3,false,true);
  }
  if(turn&&!linkOnly){
    add(turn.heading);add(turn.opposite);
    add(turn.heading,3);
    if(acrossStern&&intent.exchange){
      const toward=closeArc?swing.heading:wrap(line-Math.sign(subject.rel)*forward);
      const delta=Math.atan2(router.manoeuvreKm,Math.max(radius,top*K*intent.horizon*.55))/rad;
      for(const g of [3,4]){
        add(toward,g);
        for(const n of [-2,-1,1,2])add(toward+n*delta,g);
      }
    }
    if(acrossStern||thinning){
      // A lower-power arc can preserve both the current shot and the
      // receiving flank when the shortest full-speed turn cannot.
      if(closeArc)add(swing.heading,swing.gear,true);
      for(const sign of [turn.direction,-turn.direction]){
        add(own.h+sign*155,2);
        add(own.h+sign*135,3);
        add(own.h+sign*155,4);
        if(acrossStern&&intent.exchange)add(own.h+sign*165,4);
      }
    }
    // If the loaded enemy owns the short crossing, pace on the usable
    // quarter instead of maintaining an indefinite full-speed escape.
    if(ref.dist>sustained&&ref.gain<0){
      const side=Math.sign(subject.rel)||combo.side||1;
      const stern=director.planner.salvoPostures?.stern||140;
      add(line-side*stern,2);add(line-side*stern,3);
    }
  }
  if(!linkOnly){
    add(course);
    add(line-forward);add(line+forward);
  }
  if(!linkOnly&&(path.points.length>1||reason==='open_secondary_route')){
    const corner=path.points[0],exit=path.points[1];
    if(exit&&distance(own,corner)<radius*2+top*K*8)add(bearing(corner,exit));
    add(course-18);add(course+18);
    add(course,3);
    if(Number.isFinite(aiming))add(aiming,3);
  }else if(!linkOnly){
    add(line-56);add(line+56);
    if(intent.riskShips.length>1||subject.d<sustained){
      add(line-forward,3);add(line+forward,3);
    }
  }
  // Evaluate the motion of the vessel, not the current angular label:
  // once through the turn, do not let a target switch undo its progress.
  // One first rejection per proposal. These counts precede checked[],
  // the short execution reviews of the finalists in the replay.
  const rejected=forecast.rejected={};
  const decline=reason=>{rejected[reason]=(rejected[reason]||0)+1;};
  forecast.linksContacts=!!intent.link;
  forecast.sustainedRangeKm=sustained;
  for(const w of wishes){
    if(!w.continueLeg&&combo.mode==='heading'&&combo.gear===w.g&&Math.abs(signed(w.h-combo.heading))<2){
      decline('same_course');continue;
    }
    const c={mode:'heading',heading:w.h,gear:w.g,side:combo.side,target:combo.target};
    if(!opensFiringLine(obs.lineReview,c)){decline('firing_line');continue;}
    if(director.intentBlocked?.(c,obs.now)){decline('execution');continue;}
    const recover=w.g===1?{after:recoverAt-obs.now,combo:{...c,gear:2}}:null;
    const v=recover?preview(obs,director,intent,router,c,waypoint,samples,recover):simulate(c);
    if(!v){decline('unavailable');continue;}
    v.waterGain=progress(v);
    v.recover=recover;
    const quarter=w.quarter&&productiveQuarter(v,ref,intent);
    if(recover&&(!quarter||v.gap<router.manoeuvreKm)){
      decline(comparable(v)?'power_and_exit':courseLimit(v));continue;
    }
    // A shorter water route alone cannot pay for a large swing through
    // two active firing directions. Apply this only when there is still
    // a gun line to keep and the swing recovers no secondary station.
    if(intent.exchange&&comparable(v)&&!quarter&&!linkOnly&&!recover&&v.closing&&
       (v.gain>ref.gain||v.lateSide>ref.lateSide)&&
       (v.beam>ref.beam||v.near>ref.near||v.peak>.42||intent.fading||intent.detached)){
      v.arrivalReturn=exchangeReturn(intent,ref,v);
    }
    if(intent.exchange&&comparable(v)&&!v.arrivalReturn&&!quarter&&!linkOnly&&!recover&&w.g>=3&&
       v.gain>ref.gain+.35&&v.sec>=ref.sec-.05&&v.overlap<=ref.overlap+.17&&
       v.stack<=ref.stack+.12&&v.away<.20&&v.closing&&
       (v.peak>.42||v.beam>ref.beam||v.near>45||acrossStern&&v.gain<0)&&v.finalRangeGain>0){
      v.timedTurn=turnPass(intent.exchange,v,director.model,director.planner.motion,router);
    }
    if(intent.maneuver&&!quarter&&!linkOnly&&!recover&&!v.timedTurn){
      const assessed=movingReturn(intent,ref,v);
      if(assessed){v.moving=true;v.arrivalReturn=assessed;}
    }
    if(!v.arrivalReturn&&!v.timedTurn&&acrossStern&&ref.gun>0&&v.peak>Math.max(ref.peak+.12,.38)&&v.overlap>.08&&
       v.first===null&&Math.abs(signed(w.h-own.h))>65){decline('uncovered_return');continue;}
    if(!quarter&&linkOnly){decline(comparable(v)?'next_contact':courseLimit(v));continue;}
    if(!quarter&&!v.timedTurn&&!v.arrivalReturn&&!permitted(v,ref,reason,decline))continue;
    v.quarter=quarter;
    v.continuation=w.continueLeg;
    const advance=Math.abs(signed(w.h-own.h));
    const recovers=acrossStern&&recoveringExit(v,ref,intent);
    const exiting=returning&&(v.moving||recovers||closingExit(v,ref,intent));
    if(returning&&!exiting&&futileReversal(v,ref,sustained,advance)){
      decline('turn_still_opening');
      forecast.skippedReversals=(forecast.skippedReversals||0)+1;
      continue;
    }
    const steering=prior?Math.abs(signed(w.h-prior.heading)):advance;
    const direction=Math.sign(signed(w.h-own.h));
    const reversal=!!turn?.established&&direction!==turn.direction&&advance>20;
    if(returning&&turn&&advance>=70&&v.dist>sustained&&v.gain<0&&v.finalRangeGain<=0){
      decline('turn_still_opening');continue;
    }
    if(reversal&&(v.dist>sustained&&v.gain<=0&&!exiting||flight)){decline('reverse_swing');continue;}
    const rotation=turn&&advance>20&&direction===turn.direction;
    const changePenalty=reversal?Math.min(.85,.25+Math.abs(own.yaw||0)*intent.helm*.04):0;
    v.direction=turn&&advance>20?direction:0;
    const waterValue=exitPoint?clamp((v.waterGain-ref.waterGain)/radius,-1,1):0;
    v.rank=v.score-.12*clamp(steering/85)+(w.continueLeg?.26:0)+waterValue-changePenalty;
    if(v.arrivalReturn){
      // Do not subtract the geometric exposure a second time.
      v.rank+=ref.score-v.score+v.arrivalReturn.advantage;
    }
    if(exiting)v.recovering=true;
    if(v.timedTurn){
      // Replace the binary crossing penalty with time actually at risk.
      v.rank+=.21*v.beam+.55*Math.max(0,v.peak-ref.peak)-
        .7*v.timedTurn.openSamples/intent.horizon;
    }
    if(acrossStern&&closeArc&&v.direction===swing.direction&&v.finalRangeGain>0&&v.away<.16)
      v.rank+=.4;
    if(rotation&&v.gain>=ref.gain-.05&&v.peak<=Math.max(.45,ref.peak+.05))v.rank+=.2;
    // The exit is part of the return. Prefer an already protected arc
    // that is moving back to useful range over another radial escape
    // with the same instantaneous firing time. Preserve the live bank.
    if(thinning&&v.closing&&v.away<.16&&v.lateOutput>ref.lateOutput)
      v.rank+=Math.min(.7,v.lateOutput-ref.lateOutput);
    // Compare the current and fallback firing stations separately.
    // A viable return should still have a second target late in the turn.
    if(quarter){
      v.rank+=.6*(v.lateSide-ref.lateSide);
      if(intent.link)v.rank+=.4*(v.sec-ref.sec)+1.6*(v.lateBackup-ref.lateBackup)+1.45*(v.backup-ref.backup);
    }
    const productive=reason==='return_to_battery_range'&&ref.dist>sustained&&ref.away>.2&&
      v.gain>ref.gain+radius*.7&&v.peak<=Math.max(.35,ref.peak+.04)&&v.cost<=ref.cost+.4;
    if(recovers||v.moving){
      // This forecast already pays for turning through today's helm.
      // Do not count the motion cost again or renew an opening leg
      // solely because the order has not changed.
      v.fromExchange=true;
      v.rank=Math.max(v.rank,ref.score+v.arrivalReturn.advantage);
    }
    if(recovers||v.rank>=ref.score+(prior?-.05:.05)||productive&&!reversal)options.push(v);
    else decline('lower_yield');
  }
  forecast.examined=wishes.length;forecast.eligible=options.length;
  if(!options.length){forecast.reason='no_better_route';return null}
  options.sort((a,b)=>b.rank-a.rank);
  const base=director.navigationRollout(obs,combo,waypoint,null,true);
  const candidates=returnOptions(options,returning&&turn,sustained);
  const exitLane=options.find(q=>q.fromExchange);
  if(exitLane&&!candidates[0].closing&&candidates[0].lateSide<=0&&
     candidates[0].dist>sustained&&exitLane.gun>=candidates[0].gun&&
     exitLane.lateGun>=candidates[0].lateGun){
    const k=candidates.indexOf(exitLane);
    if(k>=0)candidates.splice(k,1);
    candidates.unshift(exitLane);
  }
  if(acrossStern){
    const closing=options.filter(v=>v.direction&&v.finalRangeGain>0&&v.away<.16);
    // Retain a direction through transient changes in the nominated
    // target, not a stale control. Every finalist is checked again.
    for(const dir of [turn.direction,-turn.direction]){
      const timed=closing.find(v=>v.direction===dir&&v.combo.gear===2);
      if(timed&&!candidates.includes(timed))candidates.push(timed);
    }
    if(closeArc){
      const same=closing.find(v=>v.direction===swing.direction&&v.rank>=options[0].rank-.4);
      if(same&&candidates[0]!==same){
        const k=candidates.indexOf(same);
        if(k>=0)candidates.splice(k,1);
        candidates.unshift(same);
      }
    }
  }
  const guarded=options.find(v=>v.quarter);
  if(returning&&turn&&turn.established){
    const same=options.filter(v=>v.direction===turn.direction&&(v.gain>0||v.closing&&v.lateSide>.15));
    if(same.length&&candidates[0]?.direction!==turn.direction&&candidates[0]?.gain<0&&
        candidates[0]?.dist>sustained&&!candidates.includes(same[0]))candidates.unshift(same[0]);
  }
  if(guarded&&!candidates.includes(guarded))candidates.push(guarded);
  // The same flank may alternate between two nominated ships. Reversing
  // a developed turn consumes a real rudder response on both sides.
  // Prefer a checked continuation with comparable access; if it fails
  // live checks its alternatives remain in the shortlist.
  if(returning&&turn?.established&&Math.abs(subject.rel)>110&&candidates[0]?.direction!==turn.direction){
    const lead=candidates[0];
    const keep=options.find(q=>q.direction===turn.direction&&q.closing&&q.away<.16&&
      q.lateSide>=lead.lateSide-.05&&q.sec>=lead.sec-.05&&q.lateGun>=lead.lateGun-.05&&
      q.near<=Math.max(45,lead.near)&&q.beam<=lead.beam&&q.peak<=Math.max(.38,lead.peak)&&
      q.overlap<=lead.overlap+.05&&q.dist<=lead.dist+radius);
    if(keep){
      const at=candidates.indexOf(keep);
      if(at>=0)candidates.splice(at,1);
      candidates.unshift(keep);forecast.keepDirection=turn.direction;
    }
  }
  forecast.checked=[];
  for(const best of candidates){
    if(flight&&!passesIncoming(flight,incomingPass(obs.impacts,best.poses,director.planner.torpedoHull))){
      forecast.incomingDeferrals=(forecast.incomingDeferrals||0)+1;
      continue;
    }
    // North #406. Protect the next real group. A later second bank
    // must not send a checked, ongoing turn back out of gun range.
    const restoring=returning&&intent.underway&&turn?.established&&best.direction===turn.direction&&
      best.closing&&best.gain>ref.gain&&best.lateSide>ref.lateSide&&best.sec>=ref.sec&&
      best.peak<=ref.peak&&best.near<=ref.near&&best.beam<=ref.beam&&best.overlap<=ref.overlap;
    if(expected&&expected.first!==null&&(thinning||best.recover||expected.first<=intent.helm+1)&&
       !nextSalvo(expected,batteryWindow(obs,director.model,chosen,best.poses.slice(0,33)),best.arrivalReturn||restoring)){
      forecast.gunDeferrals=(forecast.gunDeferrals||0)+1;
      continue;
    }
    const n=director.navigationRollout(obs,best.combo,waypoint,null,true);
    const crossing=best.beam===0&&best.near<=45&&best.stack===0&&best.overlap<.15&&best.away<.16&&
      best.gain>ref.gain+.6&&best.end.speed>=.58*top&&n.terminalSpeed>=.50*top;
    const hold=physicalHold(n,base,reason,crossing,best.timedTurn||best.arrivalReturn),allowed=hold===null;
    forecast.checked.push({heading:best.combo.heading,gear:best.combo.gear,direction:best.direction,
      rangeGained:best.gain,finalRangeGain:best.finalRangeGain,allowed,hold,
      armedOverlap:n.armedOverlap,closestArmedPass:n.closestArmedPass,
      angleExposure:n.exposedSeconds,referenceExposure:base.exposedSeconds,
      beam:n.bbExposure,dual:n.maxDualRun,near:n.peakCloseAngle,
      freedom:n.freedom,minClear:n.minClear,collision:!!n.collision,torpedo:!!n.torpedoRisk,flight:n.flightExposure});
    if(!allowed)continue;
    if(restoring&&!best.arrivalReturn&&expected?.first!=null)forecast.checked.at(-1).currentGroup=true;
    if(best.recover){
      const resume=director.navigationRollout(obs,best.combo,waypoint,null,true,best.recover);
      if(!physical(resume,base,reason)||n.armedOverlap||n.closestArmedPass<=12||n.nearTorpedo||
         n.minClear<router.manoeuvreKm||resume.minClear<router.manoeuvreKm||resume.nearTorpedo){
        forecast.checked.at(-1).allowed=false;
        forecast.checked.at(-1).hold='no_protected_acceleration';
        continue;
      }
    }
    if(best.recover||flight||best.gap<router.manoeuvreKm||best.timedTurn||best.arrivalReturn){
      const slow={...obs,applied:{...obs.applied,navigationWait:Math.max(.5,obs.applied.navigationWait||0,obs.controlLag||0)}};
      const delayed=preview(slow,director,intent,router,best.combo,waypoint,samples,best.recover);
      let tested=null;
      if(best.arrivalReturn&&delayed){
        const held=preview(slow,director,intent,router,combo,waypoint,samples);
        tested=held&&(best.moving?movingReturn(intent,held,delayed):exchangeReturn(intent,held,delayed));
        if(!best.moving&&best.fromExchange&&tested&&!recoveringExit(delayed,held,intent,tested))tested=null;
        if(tested&&expected?.first!=null){
          const guns=v=>batteryWindow(obs,director.model,chosen,v.poses.slice(0,33));
          if(!nextSalvo(guns(held),guns(delayed),tested))tested=null;
        }
      }
      if(!comparable(delayed)||best.recovering&&(!delayed.closing||delayed.finalRangeGain<=0||delayed.away>=.16)||(best.arrivalReturn?!tested:best.timedTurn?
         !turnPass(intent.exchange,delayed,director.model,director.planner.motion,router):
         delayed.beam>ref.beam||delayed.near>Math.max(45,ref.near+1))||
         flight&&!passesIncoming(flight,incomingPass(obs.impacts,delayed.poses,director.planner.torpedoHull))){
        forecast.checked.at(-1).allowed=false;
        forecast.checked.at(-1).hold='delayed_response';
        continue;
      }
      forecast.delayedClearanceKm=delayed.gap;
      if(tested)forecast.arrivalReturn={...best.arrivalReturn,moving:!!best.moving,lateAdvantage:tested.advantage,
        horizon:intent.horizon,weaponReleaseAuthorized:false};
    }
    const goal={x:best.end.x,n:best.end.n};
    if(best.recover){
      forecast.resume={after:best.recover.after,gear:best.recover.combo.gear};
      decision.strategy.gearFloor=1;
      decision.strategy.gearFloorReason='measured_pursuer_with_checked_exit';
    }
    const record={battle:obs.battleId,now:obs.now,id,heading:best.combo.heading,gear:best.combo.gear,
      quarter:best.quarter,recoverAt:best.recover?recoverAt:null,
      sector:{x:subject.enemy.x,n:subject.enemy.n},point:goal,direction:best.direction,
      response:intent.helm+radius/(K*top),reason};
    director.attackLeg=record;
    const sustainedTurn=returning&&turn&&(acrossStern||intent.fading||intent.underway)&&best.direction&&best.finalRangeGain>0&&best.away<.16&&
      Math.abs(signed(best.combo.heading-own.h))>=60;
    if(sustainedTurn){
      // Only an actual change of aspect can extend this short memory.
      // A plan repeatedly interrupted on the same heading must expire.
      const renew=!closeArc||swing.direction!==best.direction||
        signed(own.h-swing.startHeading)*swing.direction>=30;
      director.turnHint={...record,bearing:subject.bearing,at:obs.now,swing:true,
        startHeading:renew?own.h:swing.startHeading,until:renew?obs.now+record.response:swing.until};
    }else if(best.direction&&!closeArc)director.turnHint={direction:best.direction,bearing:subject.bearing,
      at:obs.now,until:obs.now+record.response,battle:obs.battleId};
    Object.assign(forecast,{active:true,reason:best.continuation?'continue_checked_course':reason,
      quarter:best.quarter,kept:best.continuation,selected:summary(best),destination:goal,direction:best.direction,
      closingExit:!!best.recovering});
    return best.combo;
  }
  if(returning&&turn?.established&&closeArc&&forecast.gunDeferrals>0&&expected?.first!=null&&
     ref.sec===0&&combo.gear>0){
    const coast=coastForBattery(obs,director,router,waypoint,combo,chosen,turn);
    if(coast){
      Object.assign(forecast,{active:true,reason:'coast_through_ready_battery',direction:turn.direction,
        selected:{heading:coast.heading,gear:coast.gear},quarter:true});
      return coast;
    }
  }
  forecast.reason='short_term_safety';return null;
}
module.exports={batteryOutput,coastalTraffic,coastalTurn,shapeApproach,entryScreen,screenedEntry,productiveAstern,improvesStation,transitionCourse,sternPaceUntil,incomingPass,passesIncoming,arrivalArc,batteryWindow,retainsWindow,nextSalvo,recoveringExit,coveredContinuation,pacedApproach,physicalHold,futileReversal,returnOptions,chaseCorridor,pursuitTracks,productiveIntercept,outerPass,returnHorizon,roundHeadland,approachInnerLane,returnTurn,checkedRoute,pocketExit,reviewCourse,needCourse,flankExposure,permitted,physical,exchangeReturn,movingReturn};
