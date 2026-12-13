// Live battle 9 (2026-12-09) stopped at 476 s: the planner emitted combo.mode 'route', which the decision
// foundation rejected as an invalid commitment. Every combo mode literal in the planner sources must be accepted.
'use strict';
const fs=require('fs'),path=require('path'),assert=require('assert');
const {COMMITMENT_MODES}=require('../wows_autopilot/decision_foundation.js');
const sources=['sustained_tactics.js','battle_director.js','engagement_line.js','reload_hull_cycle.js']  // board_planner controls are not commitments;
let checked=0;
for(const f of sources){
  const file=path.join(__dirname,'../wows_autopilot',f);if(!fs.existsSync(file))continue;
  for(const line of fs.readFileSync(file,'utf8').split('\n')){
    if(/lockTarget|strategy=|strategy\.mode/.test(line))continue;  // strategy objects carry their own mode names
    for(const m of line.matchAll(/mode:'([a-z_]+)'/g)){
      if(!/target|heading|gear|angle|side/.test(line))continue;  // only combo literals
      assert(COMMITMENT_MODES.includes(m[1]),f+': combo mode '+m[1]+' not accepted by the decision foundation');checked++;
    }
  }
}
assert(checked>0,'no combo mode literal found');
console.log('commitment modes ok',checked);
