const fs=require('fs'),{rankNeutralStops}=require('../wows_autopilot/terminal_braking.js');
const m=require('../wows_autopilot/shared_motion.js').createDynamics(JSON.parse(fs.readFileSync(0,'utf8')));
const {rows}=JSON.parse(fs.readFileSync('output/wp-reports/WP3-Shards-dynamic-screen.json'));
const r=[];
for(const x of rows.filter(x=>x.now>=369&&x.now<=391)){
  const controls={telegraph:x.applied.gear,rudder:x.applied.rudder};
  r.push({t:x.now,...rankNeutralStops(m,x.motion,controls,x.destination.destination)});
  const next=rows[x.now+1].applied,after={telegraph:next.gear,rudder:next.rudder};
  const halfway=m.advance(m.advance(x.motion,after,.25),after,.25);
  r.push({t:x.now+.5,...rankNeutralStops(m,halfway,after,x.destination.destination)});
}
fs.writeFileSync('output/wp-reports/WP3-stop-timing-envelope.json',JSON.stringify(r,null,2));
console.log(r.filter(x=>x.worst<=.075));
