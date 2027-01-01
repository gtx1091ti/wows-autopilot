'use strict';
// Compressed map-space boxes. Sweep only the tiles crossed by the segment;
// a tile max bounds its children but never decides a blockage by itself.
const {inflateSync}=require('node:zlib');
const {createHash}=require('node:crypto');
// The columns are in scene metres. Match shell_path.scene_height before
// comparing a physical trajectory with them. At 442 observed terrain contacts
// the median surface of the bilinear grid was 14.7 m above the actual
// collision point. Only offset the compression, never raise a knot above the
// original curve. This preserves both endpoints, the calibrated close-range
// display and the concavity that the tile sweeps below rely on.
function terrainHeight(h){
  const y=.98*h;
  return Math.min(h,y/(1+Math.max(0,y)/740)+14.7);
}
// Packed tables hold physical decimetres. Convert once when a curve is
// loaded, never in the query, and leave the shared source data untouched.
function sceneTable(raw){
  return Uint16Array.from(raw,v=>Math.round(terrainHeight(v*.1)*10));
}
function decodeColumns(m,coast=null){
  const {size,cellKm,lowerKm,tile,rawPerUnit}=m;
  if(m.schema!==2||m.frame!=='centered_east_north_km'||!Number.isInteger(size)||size<1||size>4096||
    tile!==16||size%tile||!Number.isFinite(lowerKm)||!Number.isFinite(cellKm)||cellKm<=0||rawPerUnit!==.01)
    throw Error('invalid terrain column grid');
  const buf=inflateSync(Buffer.from(m.data,'base64'),{maxOutputLength:size*size*2});
  if(buf.length!==size*size*2||createHash('sha256').update(buf).digest('hex')!==m.digest)
    throw Error('terrain column checksum mismatch');
  const cells=new Uint16Array(buf.buffer,buf.byteOffset,buf.length/2);
  // A companion file is tied to the unmodified grid, never to a map size alone.
  // Only the clipped +4 shelf changes. Preserve every water cell and higher ridge.
  if(coast){
    if(coast.schema!==1||coast.space!==m.space||coast.build!==m.build||coast.source!==m.digest||
       !Number.isInteger(coast.count)||coast.count<1||coast.count>cells.length)throw Error('incompatible shell shelf');
    const patch=inflateSync(Buffer.from(coast.heights,'base64'),{maxOutputLength:coast.count*2});
    if(patch.length!==coast.count*2||createHash('sha256').update(patch).digest('hex')!==coast.digest)
      throw Error('corrupt shell shelf');
    const fitted=new Uint16Array(patch.buffer,patch.byteOffset,coast.count);
    let k=0;
    for(let i=0;i<cells.length;i++)if(cells[i]===400){
      if(!(fitted[k]>0&&fitted[k]<=400))throw Error('invalid shell shelf');
      cells[i]=fitted[k++];
    }
    if(k!==coast.count)throw Error('shell shelf count mismatch');
  }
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
    if(next>t&&visit(i,j,t,next)===false)return false;
    if(next>=stop)break;
    if(tx===next){i+=sx;tx+=ix;}
    if(ty===next){j+=sy;ty+=iy;}
    t=Math.max(t,next);
  }
}
function columnClearance(grid,a,b,d,height,scale,clearOnly=false){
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
      if(clearOnly&&gap<=0)return false;
      if(!clearOnly)box={column:i,row:j,topM:raw*m,fromKm:lo*d,toKm:hi*d};
    }
  }
  walk(x,y,dx,dy,tile,0,1,(i,j,lo,hi)=>{
    const top=peaks[j*side+i];
    if(!top)return;
    const lower=Math.min(height(lo),height(hi))-top*m;
    if(clearOnly?lower>0:lower>=worst)return;
    return walk(x,y,dx,dy,1,lo,hi,fine);
  });
  return {clearanceM:worst,blockingBox:box};
}
// The bilinear patch at (i,j) samples just one extra column and row,
// not three entire neighbouring tiles. Reuse their exact upper bound
// across rays, tied to this decoded (and coast-adjusted) immutable grid.
const patchBounds=new WeakMap();
function patchPeaks(grid){
  let result=patchBounds.get(grid);
  if(result)return result;
  const {size,tile,side,peaks,cells}=grid;
  result=peaks.slice();
  for(let j=0;j<side;j++)for(let i=0;i<side;i++){
    const x=(i+1)*tile,y=(j+1)*tile;
    let top=peaks[j*side+i];
    if(x<size)for(let k=y-tile;k<y;k++)top=Math.max(top,cells[k*size+x]);
    if(y<size)for(let k=x-tile;k<=x&&k<size;k++)top=Math.max(top,cells[y*size+k]);
    result[j*side+i]=top;
  }
  patchBounds.set(grid,result);
  return result;
}

// Heights are samples at cell centres. Use the continuous surface between
// them for a main shell, not the vertical face of the nearest sample. On a
// straight segment the bilinear terrain is quadratic, and the tabulated
// shell profile is piecewise linear. Check the interior minimum as well
// as both ends of each piece. Nothing here relaxes the water mask.
function surfaceClearance(grid,a,b,d,height,scale,segments,clearOnly=false){
  const {size,lowerKm,cellKm,tile,side,peaks,cells,rawPerUnit}=grid;
  const extent=clearOnly?patchPeaks(grid):null;
  const x=(a.x-lowerKm)/cellKm-.5,y=(a.n-lowerKm)/cellKm-.5;
  const dx=(b.x-a.x)/cellKm,dy=(b.n-a.n)/cellKm;
  if(Math.min(x,y,x+dx,y+dy)<0||Math.max(x,y,x+dx,y+dy)>=size-1)
    return columnClearance(grid,a,b,d,height,scale,clearOnly);
  const m=scale*rawPerUnit;
  let worst=Infinity,box=null;
  function fine(i,j,lo,hi){
    const k=j*size+i,p=cells[k],q=cells[k+1],r=cells[k+size],s=cells[k+size+1];
    if(!(p||q||r||s))return;
    const ground=t=>{
      const u=x+dx*t-i,v=y+dy*t-j;
      return ((1-v)*((1-u)*p+u*q)+v*((1-u)*r+u*s))*m;
    };
    // The ray can enter and leave a nonempty coastal patch at z=0.
    // Its one-sided limits still bound the gap, even if no minimum is
    // attained inside. Ignore all-water edges and a water impact itself.
    if((!dx||!dy)&&ground((lo+hi)*.5)<=0)return;
    const take=(t,gap,z)=>{
      if(gap<worst&&(z>0||(t>0&&t<1))){
        worst=gap;
        if(!clearOnly)box={column:i,row:j,topM:z,fromKm:lo*d,toKm:hi*d,atKm:t*d};
      }
    };
    let left=lo,zl=ground(left),fl=height(left)-zl;
    take(left,fl,zl);
    let knot=Math.floor(lo*segments)+1;
    while(left<hi){
      const right=Math.min(hi,knot++/segments);
      if(right<=left)continue;
      const zr=ground(right),fr=height(right)-zr;
      take(right,fr,zr);
      const delta=right-left;
      const curve=-(p-q-r+s)*m*dx*dy*delta*delta;
      const slope=fr-fl-curve;
      if(curve>0&&slope<0&&slope>-2*curve){
        const t=left-delta*slope/(2*curve);
        take(t,fl-slope*slope/(4*curve),ground(t));
      }
      if(clearOnly&&worst<=0)return false;
      left=right;fl=fr;
    }
  }
  walk(x,y,dx,dy,tile,0,1,(i,j,lo,hi)=>{
    const k=j*side+i;
    // A patch can have a neighbour across each high tile edge.
    const top=extent?extent[k]:Math.max(peaks[k],i+1<side?peaks[k+1]:0,j+1<side?peaks[k+side]:0,
      i+1<side&&j+1<side?peaks[k+side+1]:0);
    // Every low arc supplied here is concave within a range interval.
    // A binary query can also skip a whole tile known to be clear.
    if(!top)return;
    const lower=Math.min(height(lo),height(hi))-top*m;
    if(clearOnly?lower>0:lower>=worst)return;
    return walk(x,y,dx,dy,1,lo,hi,fine);
  });
  return {clearanceM:worst,blockingBox:box};
}

module.exports={decodeColumns,columnClearance,surfaceClearance,terrainHeight,sceneTable};
