const fs=require('node:fs'),assert=require('node:assert/strict'),{spawnSync}=require('node:child_process');
const first=JSON.parse(fs.readFileSync('output/decision-foundation-packet-example.json','utf8'));
const stale=structuredClone(first);stale.now+=5;
const fresh=structuredClone(first);fresh.now+=1;fresh.packet.sequence++;fresh.packet.gameClock++;
fresh.packet.bankObservedAt++;fresh.packet.visibleEnemies.forEach(e=>e.observedAt++);
const result=spawnSync(process.execPath,['tools/plan_sustained_packet.cjs'],{
  input:[first,stale,fresh].map(x=>JSON.stringify(x)).join('\n')+'\n',encoding:'utf8',windowsHide:true,timeout:30000});
assert.equal(result.status,0,result.stderr);
const rows=result.stdout.trim().split(/\r?\n/).map(JSON.parse);
assert.equal(rows.length,3);assert.equal(rows[0].status,'planning_proposal');assert.equal(rows[1].status,'observation_rejected');
assert.equal(rows[2].status,'planning_proposal');assert.equal(rows[2].sourceSequence,2);
assert(rows.every(r=>r.execute===false&&r.weaponReleaseAuthorized===false));
fs.writeFileSync('output/decision-foundation-proposal-example.json',JSON.stringify(rows[0],null,2));
fs.writeFileSync('output/decision-foundation-cli-check.json',JSON.stringify({passed:true,requests:3,rejections:1,continuedAfterRejection:true,clientInputs:0},null,2));
console.log(JSON.stringify({passed:true,requests:3,clientInputs:0}));
