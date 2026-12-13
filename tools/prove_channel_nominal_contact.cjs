'use strict';
// A swept hull that contains a point strictly inside an opaque source pixel
// has already made contact. A negative result is conclusive only when this
// test prunes every legal pulse sequence on the nominal v8 trajectory.
const fs=require('node:fs');
const {createDynamics}=require('../wows_autopilot/shared_motion.js');
const request=JSON.parse(fs.readFileSync(0,'utf8'));
const model=createDynamics(request.bundle),mask=Buffer.from(request.alpha,'base64');
const {x0,n0,dx,dn,width,height}=request.grid;
if(mask.length!==width*height)throw Error('native mask dimensions differ');
const halfAxis=.28205-.0336;
function witness(state){
  const theta=state.heading_deg*Math.PI/180;
  const ux=Math.sin(theta),un=Math.cos(theta);
  for(const offset of [halfAxis,-halfAxis,0,halfAxis/2,-halfAxis/2]){
    const col=(state.x+ux*offset-x0)/dx,row=(n0-state.north-un*offset)/dn;
    const i=Math.floor(col),j=Math.floor(row);
    if(i>=0&&i<width&&j>=0&&j<height&&mask[j*width+i]&&
       Math.min(col-i,1-col+i,row-j,1-row+j)>1e-8)return true;
  }
  return false;
}
let nodes=0,contacts=0,unresolved=0,latest=0,example=null;
function visit(state,control,t,path){
  nodes++;
  const ticks=Math.min(8,240-t);
  let atHalfStep=null,coast=state;
  for(let i=1;i<=ticks;i++){
    coast=model.advance(coast,control,.25);
    if(i===2)atHalfStep=coast;
    if(witness(coast)){contacts++;latest=Math.max(latest,t+i);return;}
  }
  if(t+ticks===240){unresolved++;example=path;return;}
  // A new pulse can change only one axis, after four observations (2 s).
  // Every extension shares the prefix up to its earliest possible ACK.
  for(const [key,dg,dr] of [['q',0,-1],['e',0,1],['s',-1,0],['w',1,0]]){
    const c={telegraph:control.telegraph+dg,rudder:control.rudder+dr};
    if(c.telegraph< -1||c.telegraph>4||Math.abs(c.rudder)>2)continue;
    // Allow reverse even before stopping. Exhaustion of this superset also
    // rules out the restricted reverse-after-stop programs.
    visit(coast,c,t+8,path.concat([[t*.25,key]]));
    if(unresolved)return;
  }
  visit(atHalfStep,control,t+2,path);
}
visit(request.start,request.control,0,[]);
console.log(JSON.stringify({nominal_only:true,criterion:'interior hull station inside native opaque pixel',
  horizon_s:60,ack_delay_s:2,observation_s:.5,nodes,contacts,unresolved,latest_contact_s:latest*.25,
  classification:unresolved?'not_proven':'no_escape_even_on_nominal_branch',unpruned_example:example}));
