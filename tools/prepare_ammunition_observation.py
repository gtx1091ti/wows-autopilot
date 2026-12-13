"""Stage a bounded read-only ammo experiment; never deploy or resume a probe."""
import hashlib,json
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def main():
    source=ROOT/'sandbox/TelemetryProbe/Main.py';payload=source.read_bytes();compile(payload,str(source),'exec')
    digest=hashlib.sha256(payload).hexdigest()
    limits=json.loads((ROOT/'output/probe-capture-limit-validation.json').read_text(encoding='utf-8'))
    if not limits['passed'] or limits['source_sha256']!=digest:raise ValueError('current probe capture limits need validation')
    base=json.loads((ROOT/'sandbox/TelemetryProbe/fields.json').read_text(encoding='utf-8'))
    keep={'battleInfo':['battleType','scenario','mapName','isReplayPlaying','duration'],
          'battleState':['battleState','finishReasonId','resultId','winnerTeamId'],
          'selfVehicle':['selectedWeapon','selectedAmmo','selectedNextAmmo'],
          'weapon':['type','state','groupsCount','canForceReload'],
          'gun':['id','index','state','type','yaw','status'],
          'gunTarget':['rotated','invalid','unreachable'],
          'gunsCount':['countGuns','countAliveGuns','countReloadedGuns','countActiveGuns'],
          'camera':['observing','observedShipId','isBinocular','isAnimating']}
    for name,fields in keep.items():
        if not set(fields)<=set(base['global'].get(name,[])):raise ValueError('field not present in reviewed allowlist: '+name)
    identity='ammo-observation-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    config={'revision':identity,'global':{name:keep.get(name,[]) for name in base['global']},
        'entity':{name:fields for name,fields in base['entity'].items()},
        'include_diagnostics':False,'include_port_progress':False,'inspect_ship_motion':False,
        'enable_projection_queries':False,'enable_fast_projection':False,'trace_limit':0,
        'capture_limits':{'id':identity,'purpose':'field_capture','wall_seconds':90,'samples':180,'start_when':'battle_active'}}
    destination=ROOT/'output/ammunition-observation-fields.json'
    destination.write_text(json.dumps(config,indent=2),encoding='utf-8')
    if destination.stat().st_size>32768:raise ValueError('probe field config exceeds existing bound')
    installed=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/Main.py')
    installed_hash=hashlib.sha256(installed.read_bytes()).hexdigest() if installed.is_file() else None
    plan={'schema':1,'capture_id':identity,'status':'staged_awaiting_user_resume_permission','build':'13699633',
        'own_ship_parameter_id':4074714928,'source_sha256':digest,'installed_source_sha256_read_only':installed_hash,
        'installed_source_matches_staged':installed_hash==digest,'capture_limits':config['capture_limits'],
        'staged_fields':str(destination),'staged_fields_sha256':hashlib.sha256(destination.read_bytes()).hexdigest(),
        'game_inputs_allowed':[],'game_inputs_sent':0,'deployed':False,'sampling_resumed':False,
        'manual_operator_steps':['Start in an active training battle with the main battery fully loaded as AP.',
            'Select HE once and leave the current/next selection visible briefly.',
            'Force HE loading using the operator-known control; wait for loading to complete.',
            'Force AP loading; wait for completion. No firing or steering is required.'],
        'measurement':['SelfVehicle selectedAmmo/selectedNextAmmo and main getSelectedAmmoId/ammoType',
            'Weapon canForceReload and each main UI gun READY/RELOAD/SWITCHING_AMMO transitions'],
        'prerequisites':['Explicit user permission to resume this read-only sampling.',
            'Active client build/own ship/training identity match before arming.',
            'Probe may require a client restart to start a new bounded capture after a persisted pause.'],
        'stop_conditions':['90 wall seconds or 180 samples, whichever occurs first','battle exit or invalid identity','user cancellation'],
        'resume_permission_reason':'User requested offline-only work and paused in-game operation/telemetry; old AP-only records cannot establish HE/current-next or forced-reload semantics.',
        'output_expected':'New capture + unchanged source hashes + selection/loading transitions; no native input or ballistic validation authority.'}
    (ROOT/'output/ammunition-observation-plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:plan[k] for k in ('capture_id','installed_source_matches_staged','capture_limits','deployed','sampling_resumed','game_inputs_sent')}))


if __name__=='__main__':main()
