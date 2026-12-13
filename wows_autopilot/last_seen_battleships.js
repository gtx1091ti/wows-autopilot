// Alternative water tracks from a visible observation. These positions are never weapon targets.
const HORIZON=16,STEP=.5;
function waterTracks(obs,field){
  if(!field)return [];
  const tracks=[];
  for(const e of obs.enemies){
    const age=e.lastSeenAge,m=e.motionEstimate;
    if(!e.active||e.visible!==false||(e.kind||e.profile?.binding?.kind)!=='Battleship'||
       !Number.isFinite(age)||age<0||age>60||!m?.speedIsMeasured||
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
    if(poses[0].length>=2)tracks.push({id:e.id,age,poses});
  }
  return tracks;
}

function possibleBeam(own,tracks,elapsed,lineOfFire){
  if(!lineOfFire||elapsed>HORIZON)return false;
  const i=Math.round(elapsed/STEP);
  for(const track of tracks){
    const positions=track.poses[i];
    if(!positions||positions.length<2)continue;
    let count=0;
    for(const p of positions){
      const dx=p.x-own.x,dn=p.n-own.n;
      if(dx*dx+dn*dn>144)continue;
      const angle=Math.atan2(dx,dn)-own.h*Math.PI/180;
      if(Math.abs(Math.cos(angle))<=.5&&lineOfFire.mainClear(p,own))count++;
      if(count>positions.length/2)return true;
    }
  }
  return false;
}
module.exports={waterTracks,possibleBeam};
