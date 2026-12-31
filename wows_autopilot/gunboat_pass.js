'use strict';
const {K,bearing,distance,signed,wrap}=require('./sustained_tactics');

// Route scoring only. The shared CQC sight solves the fan again at the
// real launchers, rechecks the proof and waits for each reload receipt.
function admit(obs,model,targets,api){
  const q=obs.encounterOffer;
  if(!q||!obs.torpedoPostureAuthorized||![-1,1].includes(q.side)||
     !Array.isArray(q.indices)||!q.indices.length||new Set(q.indices).size!==q.indices.length||
     ![q.near,q.far,q.range,q.aim,q.speed,q.reach,q.train,q.arm,q.release].every(Number.isFinite)||
     q.range<=0||q.range>4||q.release<=0||q.release>=4||q.arm<=0||q.train<0||!(q.near>0&&q.near<q.far&&q.far<180)||
     !obs.torpedoFit||obs.torpedoAmmoId!==obs.torpedoFit.id||
     Math.abs(obs.torpedoFit.speed*K-q.speed)>1e-6||Math.abs(obs.torpedoFit.rangeKm-q.reach)>.03||
     !api.waterLine)return null;
  const target=targets.find(r=>r.tr.e.id===q.id&&r.tr.e.parameterId===q.parameter&&r.d<=4);
  if(!target||!(target.tr.e.observedRangeKm>0&&target.tr.e.observedRangeKm<=4)||
     !api.waterLine(obs.own,target.tr.e))return null;
  for(const i of q.indices){
    const rack=model.torpedoMounts?.[i],arc=rack?.arcs?.[q.side];
    if(!Number.isInteger(i)||!obs.readyTorpedoLaunchers?.includes(i)||!arc||
       q.near<arc[0]||q.far>arc[1]||rack.projectile.id!==obs.torpedoAmmoId||
       Math.abs(rack.projectile.armingTime-q.arm)>1e-6)return null;
  }
  return {q,target,tr:target.tr};
}

function addPassOrders(pass,orders){
  const {q,target}=pass;
  const chase=wrap(q.aim-q.side*q.near);
  const slide=wrap(q.aim-q.side*(q.near+q.far)/2);
  const inside=wrap(q.aim-q.side*Math.min(19,q.near*.65));
  const sweep=Math.min(24,Math.max(3,Math.round((target.d-q.release+.2)/.10)));
  for(const gear of [4,2]){
    for(const heading of [chase,slide,inside])
      orders.push({mode:'heading',heading,gear,side:q.side,target:null});
    for(const after of [Math.max(1,sweep-5),sweep]){
      orders.push({mode:'heading',heading:inside,gear,side:q.side,target:null,
        next:{after,heading:slide,gear:4}});
    }
  }
}

function passWindow(pass,path,api){
  const {q,tr}=pass;
  let best=null;
  const keep=(tr.hull?.[0]||205)*.001+.24;
  for(let i=0;i<path.length;i++){
    const own=path[i],t=.5*i,foe=tr.at(t),d=distance(own,foe);
    if(d<keep)return null; // no ram objective, even after an expected hit
    if(d>4.1)break;
    // Commit to entering the real release zone. Leave enough depth
    // for the next position receipt if the hull is still turning.
    const closingRoom=K*Math.abs(own.speed)*1.25;
    if(i%2||t>36||d>q.release-closingRoom&&!(q.full&&d<=4.))continue;
    let seconds=d/q.speed,hit=tr.at(t+seconds);
    for(let k=0;k<3;k++){
      seconds=distance(own,hit)/q.speed;
      hit=tr.at(t+seconds);
    }
    if(!(seconds>q.arm&&seconds*q.speed<q.reach))continue;
    const angle=q.side*signed(bearing(own,hit)-own.h);
    if(angle<=q.near||angle>=q.far||!api.waterLine(own,hit))continue;
    const margin=Math.min(angle-q.near,q.far-angle);
    const value=1.0+.5*Math.min(1,margin/12)+.9*(1-t/36)+
      .4*(1-Math.min(1,seconds/22))-.2*Math.max(0,q.train-t);
    if(!best||value>best.value)best={at:t,angle,range:d,value};
  }
  return best;
}

module.exports={admit,addPassOrders,passWindow};
