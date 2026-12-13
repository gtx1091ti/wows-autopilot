"""Trace ranking in isolated copies of the live JS sources; verify archived decisions."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from replay_wp2_motion_integration import ROOT, DirectorTrainingBridge, run

SEGMENTS = {"110517": [(241,244),(272,273),(306,307),(364,367),(376,377),(1026,1029),(1261,1305)],
            "115039": [(563,565),(584,584),(949,952)]}
OUT = ROOT/"output/wp-reports/S2-1"


def insert(path, anchor, added, before=False):
    source = path.read_text(encoding="utf8")
    if source.count(anchor) != 1:
        raise ValueError(f"Ambiguous or missing ranking location: {anchor}")
    path.write_text(source.replace(anchor, added+anchor if before else anchor+added),encoding="utf8")


def prepare_copy(temp):
    js = temp/"wows_autopilot"
    js.mkdir()
    for f in (ROOT/"wows_autopilot").glob("*.js"):
        shutil.copyfile(f,js/f.name)
    worker = temp/"tools/director_training_worker.cjs"
    worker.parent.mkdir()
    shutil.copyfile(ROOT/"tools"/worker.name,worker)
    for p in [worker,js/"surface_ship_catalog.js"]:
        p.write_text(p.read_text().replace("root=path.resolve(__dirname,'..')","root=process.cwd()"))
    director = js/"battle_director.js"
    tactics = js/"sustained_tactics.js"
    insert(worker,"const request = JSON.parse(line);","""
      global.audit = JSON.parse(process.env.S2_RANGES).some(([lo,hi]) =>
        request.packet.sequence >= lo-5 && request.packet.sequence <= hi) ? {} : null;
""")
    line="process.stdout.write(JSON.stringify(adapter.prepare(request.packet, request.now))+'\\n');"
    worker.write_text(worker.read_text().replace(line,"""const reply=adapter.prepare(request.packet,request.now);
      if(global.audit) reply.scoreAudit=global.audit;
      process.stdout.write(JSON.stringify(reply)+'\\n');"""))
    insert(tactics,"return {combo,score,risk,peak,tailPressure,opportunity,secondary,collision,firstDanger,",
           "auditParts:global.audit?{opportunity,secondary:.008*secondary,completionPreference,removalPreference,terminalPostureValue,pressure:-aversion*(risk/45+tailPressure*.8),collision:-100*collision,switchSide:switched?-.12:0,switchTarget:obs.commitment&&combo.target!==obs.commitment.target?-.04:0}:null,")
    insert(director,"      if(path.minClear<.6||path.collision>0||path.torpedoRisk>0||path.bbExposure>base.bbExposure+.15||",
           """      if(global.audit)(global.audit.mobileTrials||=[]).push({...path,
        angleError:Math.abs(signed(heading-obs.own.h)),baseExposure:base.bbExposure,baseRanged:base.rangedExposure,
        withinSector:inCommittedSector(signed(bearing(path.terminalPosition,target)-path.terminalHeading),side)});
""",before=True)
    insert(tactics,"const geometryTolerance=.12;", """
    if(global.audit) global.audit.geometry={minimumGeometry,minCollision,candidates:allResults.map(
      ({combo,score,geometryCost,collision,risk,opportunity,tailPressure,terminalTargetDistance})=>
       ({combo,score,geometryCost,collision,risk,opportunity,tailPressure,terminalTargetDistance}))};
""")
    insert(tactics,"results.sort((a,b)=>b.score-a.score);","""
    if(global.audit) global.audit.tactics=results.slice(0,3).map(({combo,score,auditParts,risk,tailPressure,opportunity,
      secondary,terminalPostureValue,collision,firstUseful,geometryCost,terminalTargetDistance}) =>
      ({combo,score,auditParts,risk,tailPressure,opportunity,secondary,terminalPostureValue,collision,firstUseful,geometryCost,terminalTargetDistance}));
""")
    insert(director,"let intent=this.clearanceRecoveryIntent,path=intent&&candidate(intent);","""
      if(global.audit) global.audit.retained=path?{eligible:eligible(path),path}:null;
""")
    insert(director,"choices.sort((a,b)=>a.turn-b.turn||b.path.terminalClear-a.path.terminalClear);","""
        if(global.audit) global.audit.recovery={eligible:choices.length,top:choices.slice(0,3)};
""")
    insert(director,"candidates.sort((a,b)=>score(a)-score(b));","""
    if(global.audit) {
      const project=v=>({ ...v, score:score(v), parts:{collision:1000*v.collision,torpedo:1000*v.torpedoRisk,
        exposure:.4*v.bbExposure,route:this.clearanceRecovery?-Math.min(2.5,v.terminalClear)*8:force?.1*travelCost(v):v.remaining,
        clearance:Math.max(0,.6-v.minClear)*5}});
      global.audit.navigation={startClear,force,recovery:this.clearanceRecovery,original:project(original),
        ranked:candidates.map(project)};
    }
""")
    insert(director,"candidates.sort((a,b)=>a.bbExposure-b.bbExposure||b.combo.gear-a.combo.gear||a.angleError-b.angleError||b.terminalClear-a.terminalClear);","""
    if(global.audit) global.audit.mobile=candidates.slice(0,3);
""")
    return worker


def analyze(short,worker,temp):
    import os
    capture=next((ROOT/"output/wp-reports/WP2-replay-full").glob(f"*T{short}*.json"))
    original={r["sequence"]:r for r in json.loads(capture.read_text())["rows"]}
    segments=SEGMENTS[short]
    results={}
    original_observe=DirectorTrainingBridge.observe
    original_popen=subprocess.Popen
    def launch(args,*a,**kw):
        if Path(args[1]).name=="director_training_worker.cjs":
            args=[args[0],str(worker),*args[2:]]
            kw["env"]={**os.environ,"S2_RANGES":json.dumps(segments)}
        return original_popen(args,*a,**kw)
    def observe(self,*args,**kw):
        result=original_observe(self,*args,**kw)
        seq=args[0].sequence
        if any(lo<=seq<=hi for lo,hi in segments):
            mode="after" if self.motion_bundle else "before"
            p=result["proposal"]
            assert result["suggested_controls"]==original[seq][mode]["control"],(seq,mode)
            results.setdefault(seq,{})[mode]=dict(source=p["sourceSequence"],control=result["suggested_controls"],
                speed=args[0].speed_knots,combo=p["tactical"],mode=p["strategy"]["mode"],reason=p["diagnostics"]["decisionReason"],
                guard=p["strategy"].get("navigationGuard"),mobile=p["strategy"].get("mobileFireReview"),audit=p["scoreAudit"])
        return result
    last=segments[-1][1]
    with patch.object(subprocess,"Popen",launch),patch.object(DirectorTrainingBridge,"observe",observe):
        summary=run(capture.stem,temp/"replay",sum(k<=last for k in original))
    assert not summary["failures"],summary["failures"]
    heads={lo:results[lo] for lo,_ in segments}
    timeline={seq:{m:{k:v[k] for k in ("source","control","guard","mode")} for m,v in modes.items()} for seq,modes in results.items()}
    (OUT/f"{short}.json").write_text(json.dumps(dict(capture=capture.stem,heads=heads,timeline=timeline),indent=2))
    

if __name__=="__main__":
    OUT.mkdir(exist_ok=True)
    with TemporaryDirectory() as folder:
        temp=Path(folder)
        worker=prepare_copy(temp)
        analyze(sys.argv[1],worker,temp)
