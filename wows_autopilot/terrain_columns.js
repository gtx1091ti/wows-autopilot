'use strict';
// Compressed map-space boxes. Sweep only the tiles crossed by the segment;
// a tile max bounds its children but never decides a blockage by itself.
const {inflateSync}=require('node:zlib');
const {createHash}=require('node:crypto');
function decodeColumns(m){
  const {size,cellKm,lowerKm,tile,rawPerUnit}=m;
  if(m.schema!==2||m.frame!=='centered_east_north_km'||!Number.isInteger(size)||size<1||size>4096||
    tile!==16||size%tile||!Number.isFinite(lowerKm)||!Number.isFinite(cellKm)||cellKm<=0||rawPerUnit!==.01)
    throw Error('invalid terrain column grid');
  const buf=inflateSync(Buffer.from(m.data,'base64'),{maxOutputLength:size*size*2});
  if(buf.length!==size*size*2||createHash('sha256').update(buf).digest('hex')!==m.digest)
    throw Error('terrain column checksum mismatch');
  const cells=new Uint16Array(buf.buffer,buf.byteOffset,buf.length/2);
  const side=size/tile,peaks=new Uint16Array(side*side);
  for(let j=0;j<size;j++)for(let i=0;i<size;i++){
    const k=(j>>4)*side+(i>>4),h=cells[j*size+i];
    if(h>peaks[k])peaks[k]=h;
  }
  return {size,cellKm,lowerKm,tile,rawPerUnit,cells,side,peaks};
}

// Half-open cells. Direction chooses the cell at a shared entry face. The
// normalized line parameter is shared by both levels, including negative rays.
function walk(x,y,dx,dy,width,start,stop,visit){
  const index=(p,d)=>d<0?Math.ceil(p/width)-1:Math.floor(p/width);
  let i=index(x+start*dx,dx),j=index(y+start*dy,dy);
  const sx=Math.sign(dx),sy=Math.sign(dy);
  let tx=dx?((i+(sx>0))*width-x)/dx:Infinity;
  let ty=dy?((j+(sy>0))*width-y)/dy:Infinity;
  const ix=dx?width/Math.abs(dx):Infinity,iy=dy?width/Math.abs(dy):Infinity;
  for(let t=start;t<stop;){
    const next=Math.min(tx,ty,stop);
    if(next>t)visit(i,j,t,next);
    if(next>=stop)break;
    if(tx===next){i+=sx;tx+=ix;}
    if(ty===next){j+=sy;ty+=iy;}
    t=Math.max(t,next);
  }
}
function columnClearance(grid,a,b,d,height,scale){
  const {size,lowerKm,cellKm,tile,side,peaks,cells,rawPerUnit}=grid;
  const x=(a.x-lowerKm)/cellKm,y=(a.n-lowerKm)/cellKm;
  const dx=(b.x-a.x)/cellKm,dy=(b.n-a.n)/cellKm;
  if(Math.min(x,y,x+dx,y+dy)<0||Math.max(x,y,x+dx,y+dy)>=size)return null;
  let worst=Infinity,box=null;
  const m=scale*rawPerUnit;
  function fine(i,j,lo,hi){
    const raw=cells[j*size+i];
    if(!raw)return;
    const gap=Math.min(height(lo),height(hi))-raw*m;
    if(gap<worst){
      worst=gap;
      box={column:i,row:j,topM:raw*m,fromKm:lo*d,toKm:hi*d};
    }
  }
  walk(x,y,dx,dy,tile,0,1,(i,j,lo,hi)=>{
    const top=peaks[j*side+i];
    if(!top||Math.min(height(lo),height(hi))-top*m>=worst)return;
    walk(x,y,dx,dy,1,lo,hi,fine);
  });
  return {clearanceM:worst,blockingBox:box};
}
module.exports={decodeColumns,columnClearance};
