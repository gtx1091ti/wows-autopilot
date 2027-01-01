'use strict';
// Predicted low-arc access for secondary guns. The in-game mounts decide
// when to shoot. This module supplies neither a click nor a damage claim.
const {inflateSync}=require('node:zlib');
const {surfaceClearance,sceneTable}=require('./terrain_columns');
const K=.0026854,rad=Math.PI/180;
const models=new Map();

function profile(ammo){
  const hit=models.get(ammo);
  if(hit)return hit;
  const file=require('../assets/fleet/secondary-arcs.json');
  const weapons=require('../assets/fleet/weapons.json');
  if(file.schema!==1||file.build!==weapons.build||file.source_sha256!==weapons.source_sha256||
     file.fractions!==51||!file.ranges_km.every((v,i)=>v===.5+.25*i))throw Error('secondary trajectories and fleet differ');
  const raw=file.curves[ammo],cols=file.fractions;
  if(!raw||!Number.isInteger(raw.rows)||raw.rows<2||raw.rows>file.ranges_km.length||
     raw.flight.length!==raw.rows||raw.flight.some((t,k)=>!(t>0&&Number.isFinite(t))||(k>0&&t<=raw.flight[k-1])))
    throw Error('invalid secondary trajectory: '+ammo);
  const bytes=raw.rows*cols*2;
  const z=inflateSync(Buffer.from(raw.dm,'base64'),{maxOutputLength:bytes});
  if(z.length!==bytes)throw Error('invalid secondary height grid');
  const p={ammo,cols,flight:raw.flight,heights:sceneTable(new Uint16Array(z.buffer,z.byteOffset,z.length/2)),
    maximum:file.ranges_km[raw.rows-1],height:file.height_m};
  models.set(ammo,p);return p;
}

function seconds(c,d){
  const x=Math.max(0,Math.min(c.flight.length-1,(d-.5)*4));
  const i=Math.min(c.flight.length-2,Math.floor(x));
  return (c.flight[i]+(c.flight[i+1]-c.flight[i])*(x-i))*Math.min(1,d/.5);
}
function clearArc(c,grid,scale,own,target,vx,vn){
  let d=Math.hypot(target.x-own.x,target.n-own.n);
  if(!(d>0&&d<=c.maximum))return false;
  let end=target;
  if(vx||vn){
    // The tactical ship has already advanced to the prospective launch
    // time. Only advance the target through this projectile's own flight.
    let flight;
    for(let j=0;j<3;j++){
      flight=seconds(c,d);
      d=Math.hypot(target.x-own.x+vx*flight,target.n-own.n+vn*flight);
    }
    if(!(d>0&&d<=c.maximum))return false;
    end={x:target.x+vx*flight,n:target.n+vn*flight};
  }
  const x=Math.max(0,(d-.5)*4),lo=Math.min(c.flight.length-2,Math.floor(x)),u=x-lo;
  const height=t=>{
    if(d<.5)return c.height*(1-t);
    const col=t*(c.cols-1),left=Math.min(c.cols-2,Math.floor(col)),f=col-left;
    const j=lo*c.cols+left,k=j+c.cols,h=c.heights;
    return ((h[j]+(h[j+1]-h[j])*f)*(1-u)+(h[k]+(h[k+1]-h[k])*f)*u)*.1;
  };
  const value=surfaceClearance(grid,own,end,d,height,scale,c.cols-1,true);
  return !!value&&value.clearanceM>0;
}
function bindSecondary(columns,units,parameter,hull){
  if(!columns||!Number.isInteger(parameter)||parameter<=0)return null;
  const fleet=require('./fleet_weapons');
  const bundle=fleet.secondaryFor(fleet.battery(parameter),hull);
  const names=[...new Set(bundle.mounts.map(m=>m.ammoName))];
  if(!names.length&&fleet.combatProfile(parameter).ship_class==='Destroyer')return null;
  if(!names.length||names.length>30)throw Error('unbound secondary armament');
  const shots=names.map(profile),bits=new Map(names.map((name,k)=>[name,1<<k])),all=(1<<shots.length)-1;
  // The memo belongs to one planner observation. Never conflate adjacent
  // bearings or a new direction of movement at the same measured point.
  return function evaluateFrame(){
    const memo=new Map();
    function mask(a,b,needed=all){
      const m=b.motionEstimate;
      let vx=0,vn=0;
      if(m?.speedIsMeasured&&Number.isFinite(m.eastKmPerSecond)&&Number.isFinite(m.northKmPerSecond)){
        vx=m.eastKmPerSecond;vn=m.northKmPerSecond;
      }else if(!m&&Number.isFinite(b.speed)&&Number.isFinite(b.h)){
        vx=K*b.speed*Math.sin(b.h*rad);vn=K*b.speed*Math.cos(b.h*rad);
      }
      const key=((a.x*127.13+a.n)*103.97+b.x)*101.93+b.n;
      let o=memo.get(key);
      if(!o||o.x!==a.x||o.n!==a.n||o.u!==b.x||o.v!==b.n||o.vx!==vx||o.vn!==vn){
        o={x:a.x,n:a.n,u:b.x,v:b.n,vx,vn,mask:0,checked:0};
        if(memo.size<12000)memo.set(key,o);
      }
      for(let pending=needed&all&~o.checked;pending;pending&=pending-1){
        const bit=pending&-pending,i=31-Math.clz32(bit);
        if(clearArc(shots[i],columns,units,a,b,vx,vn))o.mask|=bit;
        o.checked|=bit;
      }
      return o.mask&needed;
    }
    const clear=(a,b,mount)=>mount?!!(mask(a,b)&bits.get(mount.ammoName)):mask(a,b)!==0;
    clear.mask=mask;
    clear.bitFor=mount=>bits.get(mount.ammoName)||0;
    return clear;
  };
}
module.exports={bindSecondary,profile,seconds,clearArc};
