'use strict';
const revision=require('./client_revision');
// WP15 ballistic line of fire (user ruling 2026-12-13). The one obstruction criterion for the main battery: from our
// predicted position when the battery is ready to the target's predicted position after the shell's flight, does
// the shell arc clear the terrain?
// WP15: map-specific nested boxes and a build-bound game profile. The
// projected endpoint is already on the selected game object, no blind end gap.
const fs=require('node:fs'),path=require('node:path');
const {decodeColumns,surfaceClearance}=require('./terrain_columns.js');
const BUILD=revision.schema;
const CALIBRATION={verticalMetresPerRaw:30,marginM:0,endExclusionKm:0};

// Match shell_path.scene_height before comparing physical trajectories
// with scene terrain. At 442 observed terrain contacts the median surface
// of the bilinear grid was 14.7 m above the actual collision point. Only
// offset the compression, never raise a knot above the original curve.
// This preserves both endpoints and the calibrated close-range display.
function terrainHeight(h){
  const y=.98*h;
  return Math.min(h,y/(1+Math.max(0,y)/740)+14.7);
}

// Interval of the segment a->b (parameter 0..1) inside an oriented box, or null.
function boxInterval(a,b,box){
  const angle=box.angleDeg*Math.PI/180,c=Math.cos(angle),s=Math.sin(angle);
  const ax=a.x-box.x,an=a.n-box.n,dx=b.x-a.x,dn=b.n-a.n;
  const p=[ax*c+an*s,-ax*s+an*c],d=[dx*c+dn*s,-dx*s+dn*c],half=[box.halfLengthKm,box.halfWidthKm];
  let t0=0,t1=1;
  for(let k=0;k<2;k++){
    if(Math.abs(d[k])<1e-12){if(Math.abs(p[k])>half[k])return null;continue;}
    let ta=(-half[k]-p[k])/d[k],tb=(half[k]-p[k])/d[k];
    if(ta>tb)[ta,tb]=[tb,ta];
    t0=Math.max(t0,ta);t1=Math.min(t1,tb);
    if(t0>t1)return null;
  }
  return [t0,t1];
}
function rangeIndex(table,rangeKm){
  const r=table.rangesKm,clamped=Math.max(r[0],Math.min(r.at(-1),rangeKm));
  let i=1,hi=r.length-1;
  while(i<hi){
    const mid=(i+hi)>>1;
    if(r[mid]<clamped)i=mid+1;else hi=mid;
  }
  return [i,(clamped-r[i-1])/(r[i]-r[i-1])];
}
function shellHeight(table,rangeKm,u){
  const [i,w]=rangeIndex(table,rangeKm),f=table.fractions;
  const uu=Math.max(0,Math.min(1,u))*(f.length-1),j=Math.min(f.length-2,Math.floor(uu)),v=uu-j;
  const at=row=>row[j]+(row[j+1]-row[j])*v;
  return at(table.heightsM[i-1])*(1-w)+at(table.heightsM[i])*w;
}
function flightSeconds(table,rangeKm){
  if(!(rangeKm>0))return 0;
  // below the first table range the flight time scales with range
  if(rangeKm<table.rangesKm[0])return table.flightSeconds[0]*rangeKm/table.rangesKm[0];
  const [i,w]=rangeIndex(table,rangeKm),t=table.flightSeconds;
  return t[i-1]*(1-w)+t[i]*w;
}
// Index boxes on a coarse grid so a line only visits nearby boxes.
function indexBoxes(boxes,cellKm=2){
  const cells=new Map();
  for(const box of boxes){
    const r=box.halfLengthKm+box.halfWidthKm;
    for(let i=Math.floor((box.x-r)/cellKm);i<=Math.floor((box.x+r)/cellKm);i++)
      for(let j=Math.floor((box.n-r)/cellKm);j<=Math.floor((box.n+r)/cellKm);j++){
        const key=i+','+j;if(!cells.has(key))cells.set(key,[]);cells.get(key).push(box);
      }
  }
  return {cellKm,cells};
}
function candidates(index,a,b){
  const seen=new Set(),out=[],d=Math.hypot(b.x-a.x,b.n-a.n),steps=Math.max(1,Math.ceil(d/(index.cellKm/2)));
  for(let k=0;k<=steps;k++){
    const x=a.x+(b.x-a.x)*k/steps,n=a.n+(b.n-a.n)*k/steps;
    for(let di=-1;di<=1;di++)for(let dj=-1;dj<=1;dj++){
      const list=index.cells.get((Math.floor(x/index.cellKm)+di)+','+(Math.floor(n/index.cellKm)+dj));
      if(list)for(const box of list)if(!seen.has(box)){seen.add(box);out.push(box);}
    }
  }
  return out;
}
function createBallisticLine(model,table,calibration=CALIBRATION,columns=null){
  const grid=columns||(model.schema===2?decodeColumns(model):null);
  const index=grid?null:indexBoxes(model.boxes);
  const scale=calibration.verticalMetresPerRaw,margin=calibration.marginM,end=calibration.endExclusionKm||0;
  const memo=new Map();
  return function arc(a,b,endM=0){
    const {x,n}=a,u=b.x,v=b.n;
    if(!Number.isFinite(x)||!Number.isFinite(n)||!Number.isFinite(u)||!Number.isFinite(v))return null;
    // Numeric hash is an index only. A collision can cause a cache miss,
    // never reuse the result of a neighbouring ray at a ridge.
    if(!Number.isFinite(endM)||endM<0)return null;
    const key=(x*103.13+n)*907.37+u*101.97+v+endM*37.47;
    const hit=memo.get(key);
    if(hit&&hit.x===x&&hit.n===n&&hit.u===u&&hit.v===v&&hit.endM===endM)return hit.result;
    const d=Math.hypot(b.x-a.x,b.n-a.n);
    let worst=Infinity,blocking=null;
    if(grid){
      if(d>table.rangesKm.at(-1))return null;
      const [i,w]=rangeIndex(table,d),left=table.heightsM[i-1],right=table.heightsM[i];
      const height=u=>{
        const k=u*(left.length-1),j=Math.min(left.length-2,Math.floor(k)),v=k-j;
        return (left[j]+(left[j+1]-left[j])*v)*(1-w)+(right[j]+(right[j+1]-right[j])*v)*w+u*endM;
      };
      const result=surfaceClearance(grid,a,b,d,height,scale,left.length-1);
      if(!result)return null;
      worst=result.clearanceM;blocking=result.blockingBox;
    }else if(d>end)for(const box of candidates(index,a,b)){
      const span=boxInterval(a,b,box);if(!span)continue;
      const lo=span[0],hi=Math.min(span[1],1-end/d);if(lo>hi)continue;
      // the arc is concave: its lowest point over an interval is at one of the interval ends
      const shell=Math.min(shellHeight(table,d,lo),shellHeight(table,d,hi));
      const gap=shell-box.topRaw*scale;
      if(gap<worst){worst=gap;blocking={island:box.island,topM:box.topRaw*scale,fromKm:lo*d,toKm:hi*d};}
    }
    const result={source:'shell_arc_terrain_boxes',clear:worst>margin,clearanceM:worst,blockingBox:worst<=margin?blocking:null,rangeKm:d};
    if(memo.size>=8192)memo.clear();
    memo.set(key,{x,n,u,v,endM,result});
    return result;
  };
}
// Re-evaluate a screened planning ray from a calibrated gun. Use the
// uncompressed physical curve and correct its chord before scene conversion,
// as in GameVisibility.review_mounts. No optimistic spread or high endpoint.
function bindMountArc(assets,build,id,ammo,table,columns){
  if(!id||!revision.calibrated(build,BUILD))return null;
  const file=path.join(assets,'fleet','muzzle-geometry.json');
  if(!fs.existsSync(file))return null;
  const fit=JSON.parse(fs.readFileSync(file,'utf8'));
  const meta=fit.schema===1&&fit.build===BUILD&&fit.ships?.[id]?.[ammo];
  if(!meta?.origins||!(meta.shots>0))return null;
  const heights=table.heightsM;
  return function mountArc(a,b,endM,index,parameter){
    const position=meta.origins[index*256];
    if(parameter!==id||!position||![a.h,a.speed,a.x,a.n,b.x,b.n,endM,...position].every(Number.isFinite))return null;
    const r=Math.hypot(b.x-a.x,b.n-a.n);
    if(!(r>0))return null;
    const h=a.h*Math.PI/180,along=position[0]+a.speed*meta.travel_m_per_kn;
    const bore={x:a.x+.001*(Math.sin(h)*along+Math.cos(h)*meta.starboard_m+meta.barrel_m*(b.x-a.x)/r),
      n:a.n+.001*(Math.cos(h)*along-Math.sin(h)*meta.starboard_m+meta.barrel_m*(b.n-a.n)/r)};
    const d=Math.hypot(b.x-bore.x,b.n-bore.n);
    if(!(d>=table.rangesKm[0]&&d<=table.rangesKm.at(-1)))return null;
    const [i,w]=rangeIndex(table,d),left=heights[i-1],right=heights[i];
    const rise=position[1]-((1-w)*left[0]+w*right[0]);
    const height=u=>{
      const k=u*(left.length-1),j=Math.min(left.length-2,Math.floor(k)),v=k-j;
      return terrainHeight((left[j]+(left[j+1]-left[j])*v)*(1-w)+
        (right[j]+(right[j+1]-right[j])*v)*w+rise*(1-u)+endM*u);
    };
    const ray=surfaceClearance(columns,bore,b,d,height,CALIBRATION.verticalMetresPerRaw,left.length-1);
    return ray?{clearanceM:ray.clearanceM,clear:ray.clearanceM>CALIBRATION.marginM}:null;
  };
}
// Map name as the public map gives it (IDS_SPACES/54_FAROE); null when this client has no terrain boxes for it.
function loadBallisticLine(mapName,assets=path.join(__dirname,'..','assets'),map=null,ammoId=4171219760,ownParameter=null,hull){
  if(!Number.isInteger(ammoId)||ammoId<=0)throw Error('bound shell identity required');
  const key=String(mapName||'').split('/').pop().toLowerCase();
  const local=path.resolve(assets)===path.join(revision.root,'assets');
  const base=local?path.join(revision.home,'assets'):assets,build=local?revision.build:BUILD;
  const maps=path.join(base,'maps',build),arcs=path.join(assets,'ballistics',BUILD,ammoId===4171219760?'main-ap-arcs.json':String(ammoId)+'.json');
  if(!key||!fs.existsSync(maps)||!fs.existsSync(arcs))return null;
  const space=fs.readdirSync(maps).find(d=>d.toLowerCase()===key);
  if(!space)return null;
  const file=path.join(maps,space,'terrain-columns.json');
  if(!fs.existsSync(file))return null;
  const model=JSON.parse(fs.readFileSync(file,'utf8'));
  const curves=JSON.parse(fs.readFileSync(arcs,'utf8'));
  const table=curves.by_ship?.[ownParameter]??curves;
  if(model.space!==space||model.build!==build||model.schema!==2||table.build!==BUILD||
     table.ammo_id!==ammoId||!table.flight_fit)throw Error('incompatible game visibility assets');
  if(map&&(!Number.isFinite(map.widthKm)||!Number.isFinite(map.heightKm)||
      Math.abs(map.widthKm-model.widthKm)>.1||Math.abs(map.heightKm-model.heightKm)>.1))return null;
  const {rangesKm:r,heightsM:h,flightSeconds:t,fractions:f}=table;
  if(!r||r.length<2||h.length!==r.length||t.length!==r.length||f.length<2||
      f.some((v,i)=>Math.abs(v-i/(f.length-1))>1e-6)||
      r.some((v,i)=>!Number.isFinite(v)||!Number.isFinite(t[i])||t[i]<=0||
        (i&&(v<=r[i-1]||t[i]<=t[i-1]))||h[i].length!==f.length||
        h[i].some(y=>!Number.isFinite(y))))throw Error('invalid game visibility table');
  const coast=path.join(base,'ballistics',build,'coasts',space+'.json');
  const columns=decodeColumns(model,fs.existsSync(coast)?JSON.parse(fs.readFileSync(coast,'utf8')):null);
  // Only the outgoing main-battery height table is in scope. Do this once
  // at load, outside the candidate loop. Do not modify time of flight.
  const mountArc=bindMountArc(assets,build,ownParameter,ammoId,table,columns);
  table.heightsM=h.map(row=>row.map(terrainHeight));
  return {space,mountArc,arc:createBallisticLine(model,table,CALIBRATION,columns),flightSeconds:km=>flightSeconds(table,km),
    secondary:ownParameter==null?null:require('./secondary_arcs').bindSecondary(columns,CALIBRATION.verticalMetresPerRaw,ownParameter,hull),
    incoming:require('./incoming_fire.js').incomingArcs(columns,CALIBRATION.verticalMetresPerRaw)};
}
module.exports={createBallisticLine,loadBallisticLine,boxInterval,shellHeight,flightSeconds,indexBoxes,CALIBRATION};
