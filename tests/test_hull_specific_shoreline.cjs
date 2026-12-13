const test=require('node:test'),assert=require('node:assert/strict');
const {hullGeometry,hullGap,sweptPixelGap}=require('../wows_autopilot/alpha_capsule.js');

test('ship-specific envelope detects contact between clear headings during a turn',()=>{
  const grid={width:40,height:40,dx:.1,dn:.1,x0:-2,n0:2,mapWidth:4,mapHeight:4};
  const mask=new Uint8Array(1600);
  for(let j=10;j<30;j++)for(let i=20;i<24;i++)mask[j*40+i]=1;
  const a={x:.2,north:-1.288,heading_deg:-30},b={...a,heading_deg:30};
  for(const [length,beam,contact] of [[.28205,.0336,false],[.2949,.0363,true]]){
    const hull=hullGeometry(length,beam),ga=hullGap(a,grid,mask,hull),gb=hullGap(b,grid,mask,hull);
    assert(ga>0&&gb>0);
    assert.equal(sweptPixelGap(a,b,ga,gb,grid,mask,0,Infinity,hull).contact,contact);
  }
  assert.throws(()=>hullGeometry(.03,.1));
});
