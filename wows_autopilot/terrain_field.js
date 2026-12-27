'use strict';
const fs=require('node:fs');
const path=require('node:path');
const crypto=require('node:crypto');
const {hullGap,sweptPixelGap}=require('./alpha_capsule.js');
const halfBeam=.0336,axis=.28205-halfBeam,step=2*axis/16;
class TerrainField{
  constructor(directory,descriptor,hull){
    this.hull=hull||{axis,beam:halfBeam};
    for(const k of ['sha256','field_id'])if(typeof descriptor[k]!=='string'||!/^[0-9a-f]{64}$/.test(descriptor[k]))
      throw Error('invalid field digest');
    const raw=fs.readFileSync(path.join(directory,descriptor.sha256+'.bin'));
    const magic=raw.length>=4?raw.toString('ascii',0,4):'';
    if(raw.length<104||crypto.createHash('sha256').update(raw).digest('hex')!==descriptor.sha256||
       !['WLF2','WLF3'].includes(magic)||raw.toString('hex',60,92)!==descriptor.field_id)throw Error('unverified field payload');
    this.rows=raw.readUInt32LE(4);this.cols=raw.readUInt32LE(8);
    const count=raw.readUInt32LE(92),edgeStart=104+4*this.rows*this.cols,edgeEnd=edgeStart+16*count;
    if(this.rows<2||this.cols<2||(magic==='WLF2'&&raw.length!==edgeEnd)||raw.length<edgeEnd)throw Error('wrong field dimensions');
    this.alpha=null;
    if(magic==='WLF3'){
      // Authenticated alpha>0 squares (same digest) for exact capsule refinement.
      if(raw.length<edgeEnd+40)throw Error('wrong alpha dimensions');
      const rows=raw.readUInt32LE(edgeEnd),cols=raw.readUInt32LE(edgeEnd+4),bytes=Math.ceil(rows*cols/8);
      if(rows<2||cols<2||raw.length!==edgeEnd+40+bytes)throw Error('wrong alpha dimensions');
      const g=[0,1,2,3].map(i=>raw.readDoubleLE(edgeEnd+8+8*i));
      if(!g.every(Number.isFinite)||g[2]<=0||g[3]<=0)throw Error('invalid alpha geometry');
      const mask=new Uint8Array(rows*cols),bits=edgeEnd+40;
      for(let k=0;k<rows*cols;k++)mask[k]=(raw[bits+(k>>3)]>>(7-(k&7)))&1;
      // For a centre in water, the closest occupied square is on the
      // shoreline. If the axis crosses an island it must also cross that
      // outline. Keep the full mask for centres in land and for swept
      // subdivision. This does not simplify or dilate a single edge.
      this.outline=mask.slice();
      for(let j=1;j<rows-1;j++)for(let k=j*cols+1;k<(j+1)*cols-1;k++)
        if(mask[k]&&mask[k-1]&&mask[k+1]&&mask[k-cols]&&mask[k+cols])this.outline[k]=0;
      this.alpha={hull:this.hull,mask,grid:{x0:g[0],n0:g[1],dx:g[2],dn:g[3],width:cols,height:rows}};
    }
    this.edgeRadius=raw.readDoubleLE(96);this.bins=new Map();this.edges=[];
    for(let i=0;i<count;i++){
      const x=raw.readDoubleLE(edgeStart+16*i),n=raw.readDoubleLE(edgeStart+16*i+8);
      const key=Math.floor(x*2)+','+Math.floor(n*2);
      if(!this.bins.has(key))this.bins.set(key,[]);
      this.bins.get(key).push(i);this.edges.push([x,n]);
    }
    const keys=['x0','n0','dx','dn','width','height'];
    keys.forEach((key,i)=>{this[key]=raw.readDoubleLE(12+8*i);});
    if(!keys.every(k=>Number.isFinite(this[k]))||!['dx','dn','width','height'].every(k=>this[k]>0))throw Error('invalid field geometry');
    this.raw=raw;this.fieldId=descriptor.field_id;
    // Aligned copy of the verified float grid (same bytes) for fast reads.
    this.data=new Float32Array(this.rows*this.cols);
    // For the bilinear interpolant each partial derivative is a convex
    // combination of neighbouring grid slopes. Measure a conservative
    // global bound from these exact bytes, including custom field shapes.
    let east=0,north=0;
    for(let k=0;k<this.data.length;k++){
      const value=this.data[k]=raw.readFloatLE(104+4*k);
      if(k%this.cols)east=Math.max(east,Math.abs(value-this.data[k-1]));
      if(k>=this.cols)north=Math.max(north,Math.abs(value-this.data[k-this.cols]));
    }
    this.gradientBound=Math.hypot(east/this.dx,north/this.dn)*(1+1e-10);
    if(this.alpha)Object.assign(this.alpha.grid,{mapWidth:this.width,mapHeight:this.height});
  }
  at(x,n){
    const col=Math.max(0,Math.min(this.cols-1,(x-this.x0)/this.dx));
    const row=Math.max(0,Math.min(this.rows-1,(this.n0-n)/this.dn));
    const i=Math.min(this.rows-2,Math.floor(row)),j=Math.min(this.cols-2,Math.floor(col)),u=col-j,v=row-i;
    const d=this.data,pos=i*this.cols+j,next=pos+this.cols;
    return (1-v)*((1-u)*d[pos]+u*d[pos+1])+v*((1-u)*d[next]+u*d[next+1]);
  }
  poseGap(x,n,h){
    if(!Number.isFinite(x)||!Number.isFinite(n)||!Number.isFinite(h))throw Error('invalid hull pose');
    const {axis,beam}=this.hull,step=2*axis/16,a=h*Math.PI/180,u=Math.sin(a),v=Math.cos(a);
    const interpolation=Math.hypot(this.dx,this.dn)/2;
    let gap=Infinity;
    for(let j=0;j<17;j++){
      const d=-axis+step*j,xx=x+d*u,nn=n+d*v;
      gap=Math.min(gap,this.at(xx,nn)-interpolation,this.width/2-Math.abs(xx),this.height/2-Math.abs(nn));
    }
    return gap-beam-step/2;
  }
  capsule(poses){
    if(!poses.length)throw Error('empty swept path');
    const g=[],axis=this.hull.axis;
    let previous=null;
    for(const [x,n,h] of poses){
      const poseGap=this.poseGap(x,n,h);
      if(previous){
        const delta=Math.abs(((h-previous.h)%360+540)%360-180)*Math.PI/180;
        const reserve=(Math.hypot(x-previous.x,n-previous.n)+axis*delta)/2;
        g[g.length-1]=Math.min(g[g.length-1],previous.poseGap-reserve);
        g.push(poseGap-reserve);
      }else g.push(poseGap);
      previous={x,n,h,poseGap};
    }
    return g;
  }
  // Refine just an ambiguous segment against the authenticated occupied
  // squares. Both endpoints and the sweep use the installed ship's hull.
  // Does not change the tracking margin or the platform's input certificate.
  pixelSweep(from,to){
    if(!this.alpha)return null;
    const {grid,mask}=this.alpha;
    const native=p=>({x:p.x,north:p.n,heading_deg:p.h});
    const a=native(from),b=native(to);
    if(![a.x,a.north,a.heading_deg,b.x,b.north,b.heading_deg].every(Number.isFinite))return null;
    const gap=p=>{
      const i=Math.floor((p.x-grid.x0)/grid.dx),j=Math.floor((grid.n0-p.north)/grid.dn);
      const water=i>=0&&i<grid.width&&j>=0&&j<grid.height&&!mask[i+grid.width*j];
      return hullGap(p,grid,water&&this.outline?this.outline:mask,this.hull);
    };
    // Consecutive segments share the same exact endpoint. Scope this
    // single sample to the current immutable field, hull and position.
    const last=this.endGap;
    const ga=last?.field===this.alpha&&last.hull===this.hull&&last.x===a.x&&
      last.north===a.north&&last.heading_deg===a.heading_deg?last.gap:gap(a);
    const gb=gap(b);
    this.endGap={field:this.alpha,hull:this.hull,...b,gap:gb};
    const r=sweptPixelGap(a,b,ga,gb,grid,mask,0,Infinity,this.hull);
    return r.contact?Math.min(0,r.lower):r.lower;
  }
  nearby(x,n,heading,margin){
    const {axis,beam:halfBeam}=this.hull;
    const ids=new Set(),r=axis+halfBeam+margin+this.edgeRadius;
    const u=Math.sin(heading*Math.PI/180),v=Math.cos(heading*Math.PI/180);
    for(let i=Math.floor(2*(x-r));i<=Math.floor(2*(x+r));i++)
      for(let j=Math.floor(2*(n-r));j<=Math.floor(2*(n+r));j++)
        for(const id of this.bins.get(i+','+j)||[]){
          const [a,b]=this.edges[id],dx=a-x,dn=b-n;
          const t=Math.max(-axis,Math.min(axis,dx*u+dn*v));
          if(Math.hypot(dx-u*t,dn-v*t)<=halfBeam+margin+this.edgeRadius)ids.add(id);
        }
    return ids;
  }
}
class BattleTerrainBinding{
  constructor(hull){this.hull=hull;this.source='unbound';this.reason=null;this.field=null;this.lastSequence=-1;}
  observe(directory,battle,sequence,binding){
    if(!binding||binding.source!=='field')throw Error('verified shoreline required');
    if(!Number.isInteger(sequence)||sequence<0)throw Error('invalid shoreline sequence');
    if(this.source==='field'){
      if(this.battle!==battle||sequence<this.lastSequence||binding.sha256!==this.digest||
         binding.field_id!==this.field.fieldId)throw Error('stale_or_changed_field_binding');
    }else{
      // Only a verified payload can replace the initial unbound state. A stale
      // or mismatched observation cannot erase or replace a known good map.
      const field=new TerrainField(directory,binding,this.hull);
      this.field=field;this.battle=battle;this.digest=binding.sha256;this.source='field';
    }
    this.lastSequence=sequence;
    return this.source;
  }
  receipt(){return {source:this.source,field_id:this.field?.fieldId||null,reason:this.reason,sequence:this.lastSequence};}
}
module.exports={TerrainField,BattleTerrainBinding};
