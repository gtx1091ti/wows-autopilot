'use strict';
// Exact distance between a capsule axis and a closed rectangular alpha pixel.
function pixelDistanceSquared(ax,an,bx,bn,left,right,bottom,top){
  const dx=bx-ax,dn=bn-an;
  let lo=0,hi=1;
  for(const [coordinate,delta,lower,upper] of [[ax,dx,left,right],[an,dn,bottom,top]]){
    if(Math.abs(delta)<1e-15){if(coordinate<lower||coordinate>upper){hi=-1;break;}}
    else{
      const t1=(lower-coordinate)/delta,t2=(upper-coordinate)/delta;
      lo=Math.max(lo,Math.min(t1,t2));hi=Math.min(hi,Math.max(t1,t2));
    }
  }
  if(lo<=hi)return 0;
  const point=(x,n)=>Math.max(left-x,0,x-right)**2+Math.max(bottom-n,0,n-top)**2;
  let best=Math.min(point(ax,an),point(bx,bn));
  const length2=dx*dx+dn*dn;
  for(const x of [left,right])for(const n of [bottom,top]){
    const t=length2?Math.max(0,Math.min(1,((x-ax)*dx+(n-an)*dn)/length2)):0;
    best=Math.min(best,(x-ax-t*dx)**2+(n-an-t*dn)**2);
  }
  return best;
}
function hullGeometry(halfLengthKm=.28205,halfBeamKm=.0336){
  if(!Number.isFinite(halfLengthKm)||!(halfBeamKm>0&&halfBeamKm<halfLengthKm)||!Number.isFinite(halfBeamKm))
    throw Error('finite capsule half dimensions in km required');
  return Object.freeze({axis:halfLengthKm-halfBeamKm,beam:halfBeamKm});
}
const DEFAULT_HULL=hullGeometry();
function boundedHullGap(s,grid,mask,cap,hull){
  const a=s.heading_deg*Math.PI/180,{axis,beam}=hull;
  const hx=axis*Math.sin(a),hn=axis*Math.cos(a),ax=s.x-hx,an=s.north-hn,bx=s.x+hx,bn=s.north+hn;
  const {x0,n0,dx,dn,width,height,mapWidth,mapHeight}=grid;
  let gap=Math.min(cap,mapWidth/2-Math.max(Math.abs(ax),Math.abs(bx))-beam,
    mapHeight/2-Math.max(Math.abs(an),Math.abs(bn))-beam);
  const radius=beam+cap;
  const imin=Math.max(0,Math.floor((Math.min(ax,bx)-radius-x0)/dx));
  const imax=Math.min(width-1,Math.floor((Math.max(ax,bx)+radius-x0)/dx));
  const jmin=Math.max(0,Math.floor((n0-Math.max(an,bn)-radius)/dn));
  const jmax=Math.min(height-1,Math.floor((n0-Math.min(an,bn)+radius)/dn));
  for(let j=jmin;j<=jmax;j++)for(let i=imin;i<=imax;i++){
    if(!mask[j*width+i])continue;
    const left=x0+i*dx,top=n0-j*dn;
    gap=Math.min(gap,Math.sqrt(pixelDistanceSquared(ax,an,bx,bn,left,left+dx,top-dn,top))-beam);
  }
  return gap;
}
function hullGap(s,grid,mask,hull=DEFAULT_HULL){
  // Expand until land or the playable boundary supplies a strict upper bound.
  // Returning the search radius as a distance would silently cap clear water.
  let cap=.06;
  for(;;){
    const gap=boundedHullGap(s,grid,mask,cap,hull);
    if(gap<cap)return gap;
    cap*=2;
  }
}
// skipAbove: bound already known elsewhere; a sub-interval whose lower bound
// is not below it cannot change the minimum and is not subdivided further.
function sweptPixelGap(a,b,ga,gb,grid,mask,depth=0,skipAbove=Infinity,hull=DEFAULT_HULL){
  const turn=((b.heading_deg-a.heading_deg+540)%360)-180;
  const travel=Math.hypot(b.x-a.x,b.north-a.north)+hull.axis*Math.abs(turn)*Math.PI/180;
  const lower=Math.min(ga,gb)-travel/2;
  if(lower>.03||lower>=skipAbove||(lower>0&&travel/2<=.0005)||ga<=0||gb<=0||depth>=12)return {lower,contact:ga<=0||gb<=0};
  const mid={x:(a.x+b.x)/2,north:(a.north+b.north)/2,heading_deg:a.heading_deg+turn/2};
  const gm=hullGap(mid,grid,mask,hull);
  const left=sweptPixelGap(a,mid,ga,gm,grid,mask,depth+1,skipAbove,hull);
  const right=sweptPixelGap(mid,b,gm,gb,grid,mask,depth+1,Math.min(skipAbove,left.lower),hull);
  return {lower:Math.min(left.lower,right.lower),contact:left.contact||right.contact};
}
module.exports={hullGap,pixelDistanceSquared,sweptPixelGap,hullGeometry};
