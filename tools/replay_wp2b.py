"""Matched pre/post-WP2b game replay, with independent strategic history and identical v8."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json, shutil, subprocess, sys
import replay_wp2_motion_integration as replay
from replay_wp2_motion_integration import ROOT,DirectorTrainingBridge

OUT=ROOT/'output/wp-reports/WP2b-replay'
def create_worker(parent,mode):
    folder=parent/mode
    js=folder/'wows_autopilot';js.mkdir(parents=True)
    for src in (ROOT/'wows_autopilot').glob('*.js'):
        shutil.copyfile(src,js/src.name)
    director=js/'battle_director.js'
    if mode=='before':
        shutil.copyfile(ROOT/'output/wp-plans/WP2b/battle_director.before.js',director)
    anchor='    this.lastStrategyMode=decision.strategy.mode;'
    source=director.read_text(encoding='utf8')
    assert source.count(anchor)==1
    director.write_text(source.replace(anchor,"""    const predicted=this.navigationRollout(obs,decision.combo,waypoint);
    decision.strategy.wp2bAudit={...predicted, navigationGuard:decision.strategy.navigationGuard||null};
"""+anchor),encoding='utf8')
    worker=folder/'tools/director_training_worker.cjs';worker.parent.mkdir()
    shutil.copyfile(ROOT/'tools'/worker.name,worker)
    for p in (worker,js/'surface_ship_catalog.js'):
        p.write_text(p.read_text().replace("root=path.resolve(__dirname,'..')","root=process.cwd()"))
    return worker

def run(capture):
    out=OUT/(capture+'.json');original=DirectorTrainingBridge.observe
    rows={};modes={}
    def observe(self,*args,**kwargs):
        v=original(self,*args,**kwargs); mode=modes.setdefault(id(self),('before','after')[min(len(modes),1)])
        w=args[0];s=args[2];p=v['proposal'];a=p['strategy']['wp2bAudit']
        rows.setdefault(w.sequence,dict(sequence=w.sequence,t=w.game_clock,hud=w.speed_knots,speed=s.speed_knots,
            x=s.x-w.map_width_km/2,n=s.north-w.map_height_km/2))[mode]=dict(source=p['sourceSequence'],
            control=v['suggested_controls'],min=a['minClear'],collision=a['collision'],newTerrain=a['newTerrainCollision'],
            end=a['terminalClear'],endPosition=a['terminalPosition'],guard=a['navigationGuard'])
        return v
    with TemporaryDirectory() as td:
        tmp=Path(td)
        workers=iter([create_worker(tmp,m) for m in ('before','after')]);launch=subprocess.Popen
        def start(args,*a,**kw):
            if Path(args[1]).name=='director_training_worker.cjs':args=[args[0],str(next(workers)),*args[2:]]
            return launch(args,*a,**kw)
        with patch.object(DirectorTrainingBridge,'observe',observe),patch.object(subprocess,'Popen',start):
            summary=replay.run(capture,tmp/'summary',shared_baseline=True)
        assert not summary['failures'] and len(rows)==summary['matched_decision_frames']==summary['available_frames']
        # Check old control decisions against the pre-change reference, including cached recommendations.
        ref=json.loads((ROOT/'output/wp-reports/WP2-attribution'/out.name).read_bytes())
        assert all(rows[r['sequence']]['before']['control']==r['after']['control'] for r in ref['rows'])
        OUT.mkdir(exist_ok=True)
        out.write_text(json.dumps(list(rows.values()),separators=(',',':')))
if __name__=='__main__':
    for capture in json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']:
        run(capture)
