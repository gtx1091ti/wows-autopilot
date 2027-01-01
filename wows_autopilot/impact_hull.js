'use strict';
const revision=require('./client_revision');
// Same local height/length sections as shell_contact.measured_hull.
// The ship ID is our own. A prospective shooting target cannot alter it.
const {inflateSync}=require('node:zlib');
const {createHash}=require('node:crypto');
const {armorFor}=require('./armor_exposure.js');
const shapes=new Map();
function impactHull(parameter,hull){
  if(!(parameter>0&&hull?.axis>0&&hull.beam>0))return hull;
  if(!shapes.has(parameter)){
    let shape=null;
    try{
      const doc=revision.fleet('fire-sections');
      const profiles=revision.fleet('fire-profiles');
      const raw=doc.sections[doc.ships[parameter]],q=profiles.ships[parameter]?.hull_m;
      if(doc.schema===1&&doc.build===revision.build&&profiles.build===doc.build&&
        profiles.source_sha256===doc.source_sha256&&doc.station_m===3&&doc.level_m===1&&
        q?.length===3&&q.every(n=>n>0&&Number.isFinite(n))&&
        raw?.rows%2===1&&raw.rows<=513&&raw.cols>0&&raw.cols<=256){
        const size=raw.rows*raw.cols*2,b=inflateSync(Buffer.from(raw.data,'base64'),{maxOutputLength:size});
        if(b.length===size&&createHash('sha256').update(b).digest('hex')===raw.sha256)
          shape={columns:raw.cols,centre:raw.rows>>1,widths:new Uint16Array(b.buffer,b.byteOffset,size/2),
            length:q[0],beam:q[1],deck:q[2]};
      }
    }catch{ /* retain the known physical hull, never borrow another profile */ }
    shapes.set(parameter,shape);
  }
  const shape=shapes.get(parameter);
  if(!shape||Math.abs(shape.length-(hull.axis+hull.beam)*1000)>1||
     Math.abs(shape.beam-hull.beam*1000)>1)return hull;
  return {...hull,shape,armor:armorFor(parameter,hull)};
}

// Linear approximation over one short chord of the moving hull. Bound the
// work by physical length, not the total range of the observed trajectory.
function sectionGap(shape,l0,u0,h0,l1,u1,h1){
  l0*=1000;l1*=1000;u0*=1000;u1*=1000;
  const x=l1-l0,y=u1-u0,z=h1-h0;
  const n=Math.max(1,Math.ceil(Math.max(Math.abs(x)/2,Math.abs(y)/3,Math.abs(z))));
  let gap=Infinity;
  for(let i=0;i<=n;i++){
    const t=i/n,l=l0+t*x,u=Math.abs(u0+t*y),h=h0+t*z;
    const r=Math.round(l/3)+shape.centre,j=Math.round(h);
    if(r>=0&&r<=shape.centre*2&&j>=0&&j<shape.columns){
      const width=shape.widths[r*shape.columns+j]/10;
      if(width>0)gap=Math.min(gap,u-width);
    }
    const d=shape.deck,b=shape.beam,v=Math.abs(l)/shape.length;
    // Exposed modules can lie between measured cross-sections.
    const water=Math.max(Math.abs(l)-shape.length,u-b*Math.max(.1,1-.89*v**4),h-d*(.9+.23*v),-h);
    const upper=Math.max(Math.abs(l)-.46*shape.length,u-b*.68,h-d*1.8,-h);
    const tower=Math.max(Math.abs(l)-.25*shape.length,u-b*.45,h-d*3,-h);
    gap=Math.min(gap,water,upper,tower);
  }
  return gap/1000;
}

module.exports={impactHull,sectionGap};
