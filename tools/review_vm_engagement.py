"""Shadow only recorded candidate membership and watch directions. No combat simulation."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.sandbox_replay_codec import _apply


def observations(path):
    frames={}
    state=None
    with gzip.open(path,'rt',encoding='utf-8') as stream:
        for record in stream:
            state=_apply(state,json.loads(record))
            if state.get('sandbox') and state.get('source_frame') is not None:
                frames[state['source_frame']]=state
    for frame in frames.values():
        board=frame['sandbox']
        ships=board['ships']
        own=next((e for e in ships if e['team']=='own'),None)
        if not own or not own.get('alive'):continue
        line=frame.get('engagement_line') or {}
        ranking=line.get('targetPriority') or {}
        yield dict(time=frame['game_clock'],seq=frame['source_frame'],own=own,
            visible=[s for s in ships if s['team']=='enemy' and s.get('alive')],
            hidden=board.get('last_seen',[]),roster=board.get('roster',[]),
            width=board['map']['width_km'],height=board['map']['height_km'],
            selected=ranking.get('selected'),rows=ranking.get('ranking',[]),
            held=(frame.get('fire_lane_hold') or {}).get('target'),
            reason=frame.get('main_hold_reason'),fire=frame.get('target_id'),
            side=(frame.get('tactic') or {}).get('firing_side'),
            goal=line.get('destination') or {},watch=frame.get('watch_bearing'),
            camera=frame.get('aim_view'),torpedoes=board.get('torpedoes'))


SHADOW=r"""
const {BattleDirector,destroyerScreen}=require('./wows_autopilot/battle_director.js');
const {fireBlocked}=require('./wows_autopilot/firing_position.js');
const {bindProfile}=require('./wows_autopilot/decision_foundation.js');
const catalog=require('./output/live-expanded-ship-catalog.json');
const byName=new Map(Object.values(catalog.ships).map(s=>[s.name,s]));
const profile=new Map(),ids=new Map(),counts={},examples={};
const director=new BattleDirector({},{},{planner:{}});
const record=(key,f)=>{
  counts[key]=(counts[key]||0)+1;
  if(!examples[key])examples[key]=[f.seq,f.time,f.selected];
};
for(const f of JSON.parse(require('node:fs').readFileSync(0,'utf8'))){
  record('live_frames',f);
  for(const e of f.roster)if(byName.has(e.name))ids.set(e.id,byName.get(e.name).parameter_id);
  for(const e of f.visible)if(e.parameter_id)ids.set(e.id,e.parameter_id);
  const pose=e=>({id:e.id,x:(e.x-.5)*f.width,n:(.5-e.y)*f.height,h:e.heading,active:true});
  const own=pose(f.own),enemies=[];
  for(const e of [...f.visible,...f.hidden]){
    const id=ids.get(e.id);
    if(id&&catalog.ships[id]&&!profile.has(id)){
      const policy={source:'range lookup only',version:'1',effectiveRangeKm:16,advantageRangeKm:7,
        closePressure:1,speedUpperKnots:55,turnRateUpperDegS:10,accelerationUpperKnotsS:5,torpedoThreatBoundDeclared:true};
      profile.set(id,bindProfile(catalog,id,policy));
    }
    enemies.push({...pose(e),profile:profile.get(id),visible:e.age_seconds==null,kind:e.kind,
      lastSeenAge:e.age_seconds,uncertainty:e.uncertainty_km});
  }
  const held=f.reason==='persistent_target_obstruction';
  const excluded=new Set(f.rows.filter(r=>r.blocked).map(r=>r.id));
  if(held)excluded.add(f.held??f.selected);
  const obs={own,enemies,blockedFireIds:excluded};
  if(f.rows.length)record('ranked_frames',f);
  if(f.rows.some(r=>r.blocked))record('any_blocked_ranked',f);
  if(held)record('obstruction_holds',f);
  if(f.selected!=null&&excluded.has(f.selected)){
    record('selected_obstructed_or_held',f);
    const available=f.rows.filter(r=>!fireBlocked(obs,r)&&r.shootable);
    record(available.length?'alternative_in_recorded_top_six':'no_alternative_in_recorded_top_six',f);
  }
  if(!f.fire&&f.goal.sourceTarget&&f.hidden.some(e=>e.id===f.goal.sourceTarget)){
    const decision={combo:{target:null,side:f.side==='左舷'?-1:1},strategy:{}};
    const old=decision.combo.side;
    director.watchSector(obs,decision,f.goal,null);
    if(decision.strategy.watchBearing?.contactId){
      record('last_seen_watch',f);
      if(decision.combo.side!==old)record('watch_changes_side',f);
    }
  }
  const risk=destroyerScreen(obs);
  if(risk.length)record('in_destroyer_range',f);
  if(risk.some(r=>r.ageSeconds>0))record('in_last_seen_destroyer_range',f);
  if(f.camera)record('camera_recorded',f);
  if(Object.keys(f.torpedoes||{}).length)record('torpedoes_recorded',f);
}
console.log(JSON.stringify({counts,examples}));
"""


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    args=parser.parse_args()
    proc=subprocess.run(['node','-e',SHADOW],cwd=ROOT,input=json.dumps(list(observations(args.archive))),
        text=True,encoding='utf8',capture_output=True)
    if proc.returncode:sys.exit(proc.stderr)
    result=json.loads(proc.stdout)
    with args.archive.open('rb') as stream:result['sha256']=hashlib.file_digest(stream,'sha256').hexdigest()
    result['scope']='One sample per live source frame. Recorded candidates only. No counterfactual motion, hits, or firing claims.'
    print(json.dumps(result,indent=2))

