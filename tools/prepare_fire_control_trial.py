"""Stage a one-shot capture config for review. Never deploy, unpause or start IO."""
import hashlib,json
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def main():
    source=(ROOT/'sandbox/TelemetryProbe/Main.py').read_bytes();compile(source,'TelemetryProbe/Main.py','exec')
    digest=hashlib.sha256(source).hexdigest()
    verification=json.loads((ROOT/'output/probe-capture-limit-validation.json').read_text())
    if not verification['passed'] or verification['source_sha256']!=digest:raise ValueError('capture guard needs validation for current source')
    fields=json.loads((ROOT/'sandbox/TelemetryProbe/fields.json').read_text(encoding='utf-8'))
    required={'global':{'gun':['id','index','state','type'],
                        'gunTarget':['rotated','invalid','unreachable'],
                        'camera':['observing','observedShipId'],'aimAssist':['collisionTime','distance']},
              'entity':{'target':['flags','atbaPriorityTarget']}}
    for section,components in required.items():
        for component,names in components.items():
            if not set(names).issubset(fields.get(section,{}).get(component,[])):raise ValueError('missing trial field '+component)
    identity='fire-control-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    fields.update(revision=identity,include_diagnostics=False,include_port_progress=False,trace_limit=0,
                  capture_limits={'id':identity,'wall_seconds':90,'samples':180})
    target=ROOT/'output/fire-control-trial-fields.json'
    target.write_text(json.dumps(fields,indent=2),encoding='utf-8')
    plan_path=ROOT/'output/fire-control-live-trial-plan.json';plan=json.loads(plan_path.read_text(encoding='utf-8'))
    plan.update(status='awaiting_user_resume_permission',source_sha256=digest,staged_fields=str(target),
                staged_fields_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),capture_id=identity,
                capture_limits=fields['capture_limits'],limit_clock='monotonic wall clock from first active battle sample',
                auto_pause_implemented=True,auto_pause_live_verified=False,capture_limit_validation='output/probe-capture-limit-validation.json',
                deployed=False,game_inputs_sent=0)
    plan_path.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'capture_id':identity,'staged_fields':str(target),'limits':fields['capture_limits'],'deployed':False},indent=2))


if __name__=='__main__':main()
