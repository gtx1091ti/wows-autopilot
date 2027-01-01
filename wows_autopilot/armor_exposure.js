'use strict';
const revision=require('./client_revision');
// Projected *first* fixed-hull contact. The plate model cannot see turrets,
// fuses, hidden layers or a server damage roll. Keep those uncertainties.
const {inflateSync}=require('node:zlib');
const {createHash}=require('node:crypto');
const {gunFor,flight,dispersion,plate,projectileProfile}=require('./gunnery.js');
const RAD=Math.PI/180;
const finite=Number.isFinite;
const models=new Map();
const zones=['water','belt','upper','ends','superstructure','deck','other','unknown'];

function armorFor(parameter,hull){
  if(!Number.isInteger(parameter)||!hull?.beam||!hull.axis)return null;
  if(!models.has(parameter)){
    let bound=null;
    try{
      const doc=revision.fleet('armor-exposure');
      const sections=revision.fleet('fire-sections');
      const facts=revision.fleet('fire-profiles');
      const link=doc.ships[parameter],data=doc.screens[link?.screen],dims=facts.ships[parameter]?.hull_m;
      const [dx,dy,da]=doc.step;
      if(doc.schema===1&&doc.build===revision.build&&sections.build===doc.build&&facts.build===doc.build&&
         doc.source_sha256===sections.source_sha256&&facts.source_sha256===doc.source_sha256&&
         link?.hull&&sections.ships[parameter]===link.hull&&data&&dims?.length===3&&
         dx>0&&dy>0&&da>0&&Number.isInteger(180/da)&&data.mm.length<=64&&data.mm.every(n=>finite(n)&&n>=0)&&
         doc.falls.length===data.levels.length&&doc.falls.every((t,i)=>finite(t)&&(!i||t>doc.falls[i-1])))
        bound={parameter,dx,dy,da,dims,data,falls:doc.falls,cache:new Map(),kernels:new Map()};
    }catch{ /* Unknown armour must never supply a protection credit. */ }
    models.set(parameter,bound);
  }
  const bound=models.get(parameter);
  if(!bound||Math.abs(bound.dims[0]-1000*(hull.axis+hull.beam))>1||
     Math.abs(bound.dims[1]-1000*hull.beam)>1)return null;
  return bound;
}

function level(model,k){
  if(model.cache.has(k))return model.cache.get(k);
  let words=null;
  try{
    const {planes,bytes,data,sha256}=model.data.levels[k];
    if(!Number.isInteger(bytes)||bytes<=0||bytes%2||bytes>8*1024*1024||planes.length!==180/model.da+1)
      throw Error('unexpected projection size');
    let end=0;
    for(const [x,y,w,h,offset]of planes){
      if(![x,y,w,h,offset].every(Number.isInteger)||offset!==end||w<=0||h<=0||w>512||h>1024)
        throw Error('invalid projection extent');
      end+=w*h;
    }
    if(end*2!==bytes)throw Error('truncated projection');
    const raw=inflateSync(Buffer.from(data,'base64'),{maxOutputLength:bytes});
    if(raw.length===bytes&&createHash('sha256').update(raw).digest('hex')===sha256)
      words=new Uint16Array(raw.buffer,raw.byteOffset,end);
  }catch{ /* Fall back to the existing outer hull. */ }
  model.cache.set(k,words);
  return words;
}

// Fold port/starboard only. Aft and forward plates are not interchangeable.
function projection(own,ux,un,x,n,fall){
  const h=own.h*RAD,s=Math.sin(h),c=Math.cos(h);
  const right=x*c-n*s,forward=x*s+n*c;
  const side=un*s-ux*c,bow=-ux*s-un*c;
  const u=side*right+bow*forward;
  return {bearing:Math.atan2(Math.abs(side),bow)/RAD,
    x:1000*((side<0?-right:right)*bow-forward*Math.abs(side)),y:-1000*u*Math.sin(fall*RAD)};
}

function views(model,bearing,fall,visit){
  if(!model||!(bearing>=0&&bearing<=180&&fall>=0&&fall<=model.falls.at(-1)))return false;
  const a=bearing/model.da,lo=Math.floor(a);
  const hi=model.falls.findIndex(v=>v>=fall),low=Math.max(0,hi-1);
  const u=hi===low?1:(fall-model.falls[low])/(model.falls[hi]-model.falls[low]);
  for(let b=low;b<=hi;b++){
    const w=b===hi?u:1-u;
    if(w<=0)continue;
    const data=level(model,b);
    if(!data)return false;
    const planes=model.data.levels[b].planes;
    visit(planes[lo],data,w*(1-a+lo));
    if(a>lo)visit(planes[lo+1],data,w*(a-lo));
  }
  return true;
}

// Profile and shell ID have both been checked against this build. The
// mechanics below describe one plate only. Overmatch never gets a bounce.
function kernel(model,ammo,km){
  if(!model||!(km>0)||projectileProfile(ammo)?.type!=='AP')return null;
  const range=Math.max(.5,Math.round(km*2)/2);
  const key=ammo+'/'+range;
  if(model.kernels.has(key))return model.kernels.get(key);
  const impact=flight(ammo,range);
  if(!impact)return null;
  const scores=new Float32Array(91*64);
  for(let i=1;i<model.data.mm.length;i++)for(let angle=0;angle<=90;angle++){
    const p=plate(ammo,impact,model.data.mm[i],angle);
    if(!p)return null;
    scores[(angle<<6)|i]=p.overmatch?-1:.75*p.ricochet+.25*(1-p.pass);
  }
  if(model.kernels.size>=48)model.kernels.delete(model.kernels.keys().next().value);
  model.kernels.set(key,scores);
  return scores;
}

function plateContact(model,shot,own){
  if(!model||!shot?.descending||shot.profile?.type!=='AP'||!(shot.slope>0))return null;
  const scores=kernel(model,shot.ammo,shot.travelKm);
  if(!scores)return null;
  const fall=Math.atan(shot.slope)/RAD;
  const p=projection(own,shot.ux,shot.un,shot.x-own.x,shot.n-own.n,fall);
  let weight=0,protectedPart=0,overmatch=0,normal=0,thickness=null,mixed=false;
  const region=new Float64Array(8);
  const ok=views(model,p.bearing,fall,([x,y,w,h,offset],data,f)=>{
    const u=p.x/model.dx-x,v=p.y/model.dy-y,i=Math.floor(u),j=Math.floor(v);
    for(let r=j;r<=j+1;r++)for(let c=i;c<=i+1;c++){
      if(c<0||r<0||c>=w||r>=h)continue;
      const word=data[offset+r*w+c],zone=word>>13;
      if(!zone||zone===7)continue;
      const k=f*(1-Math.abs(u-c))*(1-Math.abs(v-r)),score=scores[word&8191];
      if(!(k>0)||!finite(score))continue;
      weight+=k;region[zone]+=k;
      normal+=k*((word>>6)&127);
      const mm=model.data.mm[word&63];
      if(thickness!=null&&thickness!==mm)mixed=true;
      thickness=mm;
      if(score<0)overmatch+=k;
      else protectedPart+=k*score;
    }
  });
  if(!ok||weight<.5)return null;
  const max=Math.max(...region);
  return {zone:max>=weight*.6?zones[region.indexOf(max)]:'mixed',known:weight,
    plateMm:!mixed&&max>=.95?thickness:null,
    fromNormal:normal/weight,deflection:protectedPart,overmatch};
}

// One threat view is used throughout a decision. Project a concentration of
// shots around its original lead, not a new lead after the dodge. The same
// signed offsets are used for each orientation. This is a relative exposure
// integral, not the game's hit distribution.
function salvoPattern(model,parameter,ammo,km){
  const gun=gunFor(parameter,ammo);
  if(!gun)return null;
  const stats=dispersion(gun,km),curve=flight(ammo,km);
  if(!stats||!curve||!(stats.vertical>0&&stats.horizontal>0))return null;
  const scores=kernel(model,ammo,km);
  if(!scores)return null;
  return {scores,model,ammo,fall:Math.atan(.98*Math.tan(curve.fall*RAD))/RAD,
    sx:stats.horizontal/stats.sigma,sy:stats.vertical/stats.sigma};
}

function silhouette(pattern,own,line){
  if(!pattern)return null;
  const {model,fall,scores,sx,sy}=pattern;
  const p=projection(own,line.ux,line.un,line.x-own.x,line.n-own.n,fall);
  let total=0,deflection=0,thin=0,belt=0,upper=0,ends=0,unknown=0;
  const valid=views(model,p.bearing,fall,([x,y,w,h,k],data,f)=>{
    const wx=new Float64Array(w);
    for(let i=0;i<w;i++)wx[i]=Math.exp(-.5*(((i+x)*model.dx-p.x)/sx)**2);
    for(let j=0;j<h;j++){
      const wy=f*Math.exp(-.5*(((j+y)*model.dy-p.y)/sy)**2);
      for(let i=0;i<w;i++){
        const word=data[k+j*w+i];
        if(!word)continue;
        const weight=wx[i]*wy,zone=word>>13,value=scores[word&8191];
        total+=weight;
        if(zone===7||!finite(value))unknown+=weight;
        else{
          if(zone===1)belt+=weight;
          if(zone===2)upper+=weight;
          if(zone===3)ends+=weight;
          if(value<0)thin+=weight;
          else deflection+=weight*value;
        }
      }
    }
  });
  if(!valid||!finite(total)||total<=0)return null;
  const factor=model.dx*model.dy/(2*Math.PI*sx*sy);
  // Stay conservative even for a wholly oblique contact patch.
  return {cost:(total-.7*deflection)*factor,area:total*factor,
    deflection:deflection/total,overmatch:thin/total,belt:belt/total,upper:upper/total,
    ends:ends/total,unknown:unknown/total,crossM:p.x,heightM:p.y};
}
module.exports={armorFor,plateContact,salvoPattern,silhouette,projection};
