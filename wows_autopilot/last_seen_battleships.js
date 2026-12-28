// Alternative water tracks from a visible observation. These positions are never weapon targets.
const HORIZON=16,STEP=.5,TRACK_SECONDS=60;
function waterTracks(obs,field){
  if(!field)return [];
  const tracks=[];
  for(const e of obs.enemies){
    const age=e.lastSeenAge,m=e.motionEstimate;
    if(!e.active||e.visible!==false||(e.kind||e.profile?.binding?.kind)!=='Battleship'||
       !Number.isFinite(age)||age<0||age>TRACK_SECONDS||!m?.speedIsMeasured||
       !Number.isFinite(m.eastKmPerSecond)||!Number.isFinite(m.northKmPerSecond)||field.at(e.x,e.n)<=0)continue;
    const speed=Math.hypot(m.eastKmPerSecond,m.northKmPerSecond);
    if(Math.hypot(obs.own.x-e.x,obs.own.n-e.n)>12+speed*(age+HORIZON)+2)continue;
    const course=Math.atan2(m.eastKmPerSecond,m.northKmPerSecond),steps=Math.ceil((age+HORIZON)/STEP)+1;
    const poses=Array.from({length:HORIZON/STEP+1},()=>[]);
    for(const offset of [-20,-10,0,10,20]){
      let x=e.x,n=e.n;
      const route=[{x,n}];
      for(let i=1;i<=steps;i++){
        const a=course+offset*Math.PI/180*Math.min(1,(i-.5)*STEP/8);
        x+=Math.sin(a)*speed*STEP;n+=Math.cos(a)*speed*STEP;
        if(Math.abs(x)>=field.width/2||Math.abs(n)>=field.height/2||field.at(x,n)<=0)break;
        route.push({x,n});
      }
      for(let i=0;i<poses.length;i++){
        const tick=age/STEP+i,left=Math.floor(tick),f=tick-left;
        if(left+1>=route.length)break;
        const a=route[left],b=route[left+1];
        poses[i].push({x:a.x+f*(b.x-a.x),n:a.n+f*(b.n-a.n)});
      }
    }
    const reload=obs.salvoReview?.unseenBatteries?.find(q=>q.id===e.id&&q.parameterId===e.parameterId);
    if(poses[0].length>=2)tracks.push({id:e.id,age,poses,parameterId:e.parameterId,
      until:reload?.until||0,
      operational:e.profile?.binding?.mainBatteryAvailable!==false});
  }
  return tracks;
}

function possibleBeam(own,tracks,elapsed,lineOfFire,required=1){
  if(!lineOfFire||elapsed>HORIZON)return false;
  const i=Math.round(elapsed/STEP);
  let first=null;
  for(const track of tracks){
    const positions=track.poses[i];
    if(!positions||positions.length<2||track.operational===false||track.until>elapsed+.5||
       first&&first.id===track.id)continue;
    let count=0;
    for(const p of positions){
      const dx=p.x-own.x,dn=p.n-own.n;
      if(dx*dx+dn*dn>144)continue;
      const angle=Math.atan2(dx,dn)-own.h*Math.PI/180;
      if(Math.abs(Math.cos(angle))>.5)continue;
      // Assess the opponent's trajectory to our moving hull. Visibility
      // loss cannot turn our outgoing main arc into their incoming one.
      if(lineOfFire.incoming){
        const h=(own.h-(own.courseSlip||0))*Math.PI/180,step=(own.speed||0)*.0026854;
        const u=step*Math.sin(h),v=step*Math.cos(h);
        const q=lineOfFire.incoming({x:p.x,n:p.n,parameterId:track.parameterId},own,
          t=>({x:own.x+u*t,n:own.n+v*t}),true);
        if(q?.clear===false)continue;
      }else if(!lineOfFire.mainClear(p,own))continue;
      count++;
      if(count>positions.length/2){
        if(required===1||first)return true;
        first=track;
        break;
      }
    }
  }
  return false;
}
// Search guidance only. A search fix can remain useful long after it no
// longer identifies a specific side to protect. Never suppress collision,
// torpedo, or already airborne shell checks on account of this estimate.
function searchBatteryThreat(enemy,own,range,tracks,t,ballistic){
  if(enemy.visible!==false)return true;
  if(enemy.lastSeenAge>=TRACK_SECONDS&&enemy.uncertainty>=range)return false;
  const positions=tracks?.find(track=>track.id===enemy.id)?.poses[Math.round(t/STEP)];
  if(!ballistic?.incoming||!positions||positions.length<2)return true;
  // Losing vision does not make a ridge disappear. Check the stationary
  // fix and every water track with the enemy's own ballistic data.
  // A single open or unknown line is enough to keep the warning.
  const possible=p=>ballistic.incoming({parameterId:enemy.parameterId,x:p.x,n:p.n},own,null,true)?.clear!==false;
  return possible(enemy)||positions.some(possible);
}
module.exports={waterTracks,possibleBeam,searchBatteryThreat};
