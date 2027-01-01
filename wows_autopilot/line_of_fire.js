'use strict';
const {pixelDistanceSquared}=require('./alpha_capsule.js');
// One line-of-fire model shared by the director, the tactical rollouts and the secondary allocator.
//
// Calibration (feedback.md §36, 12-09): 4018 binocular, non-animating aim frames from every archived battle
// with a bound terrain field, labelled by an obsolete UI marker. The coarse navigation circles
// blocked 52% of the lines the game reported clear (845+868 of 3288) while catching 729/730 blocked ones;
// the bound terrain field with any land crossing blocked 26%. The remaining disagreements are shells passing
// over low land, so the field is read as the land length crossed by the line (hull ends excluded) and mapped to
// the observed probability that the game reports the main-battery line clear:
//   land km  0    <.3   .3-.6  .6-1  1-1.5  1.5-2  2-3   3-5   >5
//   pClear   .998 .985  .897   .797  .614   .563   .398  .197  .205
const SAMPLE_KM=.05,END_EXCLUSION_KM=.3;
const CALIBRATION=[[0,.998],[.3,.985],[.45,.897],[.8,.797],[1.25,.614],[1.75,.563],[2.5,.398],[4,.2]];
// A main salvo is credited when the line is more likely clear than not; its value is weighted by pClear.
const MAIN_LINE_MIN_P=.5;
// Unbound legacy fixtures and previews without a 3D grid retain this proxy.
// In battle the director binds the active ship's secondary trajectories.
const SECONDARY_LAND_LIMIT_KM=.3;

function probabilityForLand(landKm){
  if(!(landKm>0))return CALIBRATION[0][1];
  for(let i=1;i<CALIBRATION.length;i++){
    const [x1,y1]=CALIBRATION[i],[x0,y0]=CALIBRATION[i-1];
    if(landKm<=x1)return y0+(y1-y0)*(landKm-x0)/(x1-x0);
  }
  return CALIBRATION.at(-1)[1];
}
function circleClear(a,b,obstacles=[]){
  const dx=b.x-a.x,dn=b.n-a.n,length=dx*dx+dn*dn;
  for(const c of obstacles){
    const u=length?Math.max(0,Math.min(1,((c.x-a.x)*dx+(c.n-a.n)*dn)/length)):0;
    const x=a.x+u*dx-c.x,n=a.n+u*dn-c.n;
    if(x*x+n*n<c.radiusKm*c.radiusKm)return false;
  }
  return true;
}
// field: bound TerrainField (signed km to shore, positive over water) or null. Without a bound field the
// circle proxy is the only evidence and stays binary.
// Trace the entire game-water segment against closed land pixels, including both endpoints.
function torpedoWaterPath(field, origin, end){
  if(!field?.alpha || ![origin?.x,origin?.n,end?.x,end?.n].every(Number.isFinite))
    return 'unknown';
  const {grid,mask}=field.alpha;
  const {x0,n0,dx,dn,width,height}=grid;
  for(const point of [origin,end]){
    if(Math.abs(point.x)>=field.width/2 || Math.abs(point.n)>=field.height/2 ||
       point.x<x0 || point.x>=x0+width*dx || point.n>n0 || point.n<=n0-height*dn)
      return 'outside_map';
  }
  const minCol=Math.max(0,Math.floor((Math.min(origin.x,end.x)-x0)/dx)-1);
  const maxCol=Math.min(width-1,Math.floor((Math.max(origin.x,end.x)-x0)/dx)+1);
  const minRow=Math.max(0,Math.floor((n0-Math.max(origin.n,end.n))/dn)-1);
  const maxRow=Math.min(height-1,Math.floor((n0-Math.min(origin.n,end.n))/dn)+1);
  for(let row=minRow;row<=maxRow;row++){
    const top=n0-row*dn;
    for(let col=minCol;col<=maxCol;col++){
      if(!mask[row*width+col])continue;
      const left=x0+col*dx;
      if(pixelDistanceSquared(origin.x,origin.n,end.x,end.n,left,left+dx,top-dn,top)<=1e-18)
        return 'land';
    }
  }
  return 'water';
}
// Each lane ends at its own evaluation point on the game's water plane.
function torpedoSpreadTerrain(field, lanes){
  if(!Array.isArray(lanes) || !lanes.length)throw Error('torpedo lanes required');
  const seen=new Set();
  const paths=lanes.map(({id,origin,end})=>{
    if(id==null || seen.has(id))throw Error('distinct torpedo lane ids required');
    seen.add(id);
    const status=torpedoWaterPath(field,origin,end);
    return {id,status};
  });
  return {paths,clearCount:paths.filter(path=>path.status==='water').length};
}
// A sufficient obstruction for *potential* direct torpedo fire at a
// sampled pose. Endpoints may lie anywhere on either hull. For 13699633
// the largest of the bound surface capsules extends 0.3496 km from its
// centre. At a fixed fraction of the line, the same-radius disk covers
// every combination of launch and contact offsets. A signed field whose
// upper bound over that disk is strictly negative proves an obstruction.
// Missing field, grazing coast or uncertain endpoints keep the threat.
// This is never used to discard torpedoes already observed on the water.
function torpedoBarrier(field,a,b){
  const bound=field?.gradientBound;
  if(!field?.alpha||!Number.isFinite(bound)||bound<=0||
      ![a.x,a.n,b.x,b.n].every(Number.isFinite)||
      Math.max(Math.abs(a.x),Math.abs(b.x))>=field.width/2||
      Math.max(Math.abs(a.n),Math.abs(b.n))>=field.height/2)return false;
  const x=b.x-a.x,n=b.n-a.n,d=Math.hypot(x,n);
  if(!d||field.at(a.x,a.n)<=0||field.at(b.x,b.n)<=0)return false;
  const count=Math.ceil(d/.12),drop=bound*d/count,margin=bound*.35;
  for(let i=1;i<count;i++){
    const u=i/count,gap=field.at(a.x+x*u,a.n+n*u)+margin;
    if(gap<0)return true;
    if(gap>drop)i+=Math.floor((gap-1e-9)/drop);
  }
  return false;
}

// Re-evaluated on each candidate pose. A ship about to round an
// island cannot be dismissed solely because the present ray is blocked.
// Include a launch from its current position and a moving launch point.
function screenedApproach(field,own,enemy){
  if(![own?.h,own?.speed,enemy?.h,enemy?.speed].every(Number.isFinite)||
     enemy.visible===false||enemy.motionEstimate?.speedIsMeasured===false||
     !torpedoBarrier(field,own,enemy))return false;
  const course=(own.h-(own.courseSlip||0))*Math.PI/180,other=enemy.h*Math.PI/180;
  const vx=own.speed*.0026854*Math.sin(course),vn=own.speed*.0026854*Math.cos(course);
  const sx=enemy.speed*.0026854*Math.sin(other),sn=enemy.speed*.0026854*Math.cos(other);
  for(let t=4;t<=16;t+=4){
    const ship={x:own.x+t*vx,n:own.n+t*vn};
    if(!torpedoBarrier(field,ship,enemy)||
       !torpedoBarrier(field,ship,{x:enemy.x+t*sx,n:enemy.n+t*sn}))return false;
  }
  return true;
}

// ballistic: loadBallisticLine() result for this map, or null. With it the main battery is judged by the shell arc
// against the terrain (WP15, the one main-battery criterion); secondaries and torpedoes keep their own models.
function createLineOfFire(field,obstacles=[],ballistic=null){
  const memo=new Map();
  const measure=(a,b)=>{
    // Same four 50 m cells as the original key. Pack 12 bits per signed
    // coordinate without 32-bit bitwise truncation. Outside that domain
    // preserve the original string key; never clamp or wrap a position.
    const x=Math.round(a.x*20),y=Math.round(a.n*20),u=Math.round(b.x*20),v=Math.round(b.n*20);
    const key=x>=-2048&&x<2048&&y>=-2048&&y<2048&&u>=-2048&&u<2048&&v>=-2048&&v<2048?
       ((x*4096+y)*4096+u)*4096+v:x+','+y+'|'+u+','+v;
    const hit=memo.get(key);if(hit)return hit;
    let result;
    if(!field){
      const clear=circleClear(a,b,obstacles);
      result={source:'circle_proxy',landKm:clear?0:null,pClear:clear?1:0};
    }else{
      const d=Math.hypot(b.x-a.x,b.n-a.n),steps=Math.max(1,Math.ceil(d/SAMPLE_KM));
      let land=0;
      const maximumDrop=field.gradientBound*(d/steps);
      for(let i=0;i<=steps;i++){
        const along=d*i/steps;
        if(along<END_EXCLUSION_KM||along>d-END_EXCLUSION_KM)continue;
        const u=i/steps;
        const gap=field.at(a.x+(b.x-a.x)*u,a.n+(b.n-a.n)*u);
        if(gap<=0)land+=d/steps;
        // Skip only samples proved strictly positive. Retain the original
        // sample lattice and summation order for shore and land cells.
        else if(maximumDrop>0&&gap>maximumDrop+1e-9)
          i+=Math.min(steps-i,Math.floor((gap-1e-9)/maximumDrop));
      }
      result={source:'terrain_field',landKm:land,pClear:probabilityForLand(land)};
    }
    if(memo.size<200000)memo.set(key,result);
    return result;
  };
  return {
    measure,
    torpedoBarrier:field?.alpha?(a,b)=>torpedoBarrier(field,a,b):null,
    screenedApproach:field?.alpha?(a,b)=>screenedApproach(field,a,b):null,
    torpedoSpread:lanes=>torpedoSpreadTerrain(field,lanes),
    arc:ballistic?.arc??null,
    mountArc:ballistic?.mountArc??null,
    incoming:ballistic?.incoming??null,
    flightSeconds:ballistic?.flightSeconds??null,
    mainProbability:(a,b)=>{
      const arc=ballistic?.arc(a,b);
      return arc?(arc.clear?1:0):measure(a,b).pClear;
    },
    mainClear:(a,b)=>ballistic?.arc(a,b)?.clear??(measure(a,b).pClear>=MAIN_LINE_MIN_P),
    secondaryClear:ballistic?.secondary?.()??((a,b)=>{
      const m=measure(a,b);return m.source==='terrain_field'?m.landKm<SECONDARY_LAND_LIMIT_KM:m.pClear>=1;
    }),
  };
}
module.exports={torpedoBarrier,torpedoWaterPath,torpedoSpreadTerrain,createLineOfFire,probabilityForLand,circleClear,MAIN_LINE_MIN_P,SECONDARY_LAND_LIMIT_KM,CALIBRATION};
