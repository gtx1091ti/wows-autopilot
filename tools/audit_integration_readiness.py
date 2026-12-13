"""Read artifacts/logs and report readiness without issuing game inputs."""
import json,hashlib,sys
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
def read(relative):return json.loads((ROOT/relative).read_text(encoding='utf-8'))
catalog=read('output/map-catalog.json');motion=read('output/closed-loop-formula-trial.json')
pilot=read('output/training-combat-summary.json');vision=read('output/vision-validation.json')
binding=read('evidence/telemetry/live-catalog-validation.json');lock=read('evidence/telemetry/structured-lock-validation.json')
main_replay=read('output/main-fire-pipeline-replay.json')
weapon_ui=read('output/weapon-ui-replay.json')
structured_daily=read('output/structured-daily-cycle-evaluation.json')
live_query=read('output/live-fire-control-review.json')
live_inspection=read('output/live-fire-control-first-capture.json')
live_path=Path(live_inspection['source_jsonl']).resolve()
if not live_path.is_relative_to((ROOT/'evidence/telemetry').resolve()):raise ValueError('unexpected live evidence path')
live_payload=live_path.read_bytes()
if hashlib.sha256(live_payload).hexdigest()!=live_inspection['source_jsonl_sha256']:raise ValueError('live evidence changed')
from wows_autopilot.ranging_validation import assess_ranging
live_frames=[json.loads(line) for line in live_payload.splitlines() if line]
live_consistent=sum(assess_ranging(f)['consistent'] for f in live_frames)
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
reviewed_lock=load_reviewed_main_lock(ROOT)
lock_review=reviewed_lock.review
rows=[json.loads(line) for line in (ROOT/'output/training-combat.jsonl').read_text(encoding='utf-8').splitlines()]
ack=[e for r in rows for e in r.get('acknowledgments',[]) if e.get('confirmed') is True]
maps=set();enemy_kinds=Counter();torpedo_frames=0;frame_count=0
with (ROOT/'evidence/telemetry/integrated-combat-frames.jsonl').open(encoding='utf-8') as src:
    for line in src:
        f=json.loads(line);frame_count+=1;own=f.get('own_ship') or {}
        for info in f.get('components',{}).get('global',{}).get('battleInfo',[]):maps.add((info['data']['mapName'],info['data']['scenario'],info['data']['battleType']))
        enemy_kinds.update(s['subtype'] for s in f.get('visible_ships',[]) if s['teamId']!=own.get('teamId'))
        torpedo_frames+=bool(f.get('visible_torpedoes'))
source=ROOT/'sandbox/TelemetryProbe/Main.py'
installed=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/Main.py')
probe={'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
       'installed_sha256':hashlib.sha256(installed.read_bytes()).hexdigest(),
       'deployed':source.read_bytes()==installed.read_bytes(),'runtime_verified':bool(live_consistent),
       'runtime_verification_scope':'own ranging; visible-enemy capture start; bounded pause; reviewed single-hostile training main lock; no shot accuracy',
       'sampling_paused_by_persistent_flag':(installed.parent/'pause.json').is_file(),
       'training_resume_authorized_by_user':True,
       'new_fields':['selected_ammo_ids','hoop.gunPos','hoop.gunDir','hoop.hitPos','ammo_modifiers','minimap_length_conversion',
                     'probe_sampling.capture_elapsed_wall_seconds']}
(ROOT/'output/fire-control-probe-plan.json').write_text(json.dumps(probe,indent=2))
entries=[
 {'requirement':'结构化舰船身份与状态','status':'partial_live_evidence',
  'evidence':{'own_binding_verified':binding['own_binding_verified'],'roster_binding_verified':binding['roster_binding_verified']},
  'remaining':'单目标训练主炮锁定已验证；多目标选择、测距字段对应及跨地图尺度仍待验证'},
 {'requirement':'航行接管','status':'partial_live_evidence',
  'evidence':{'bounded_trial_rows':len(motion['rows']),'stopped_verified':motion['stopped_verified'],'uses_astar_route':motion['uses_astar_route']},
  'remaining':'完整操作域和跨地图泛用性未验收'},
 {'requirement':'联合战斗与副炮/消耗品','status':'partial_live_evidence',
  'evidence':{'pilot_rows':len(rows),'recorded_confirmed_actions':[e['action'] for e in ack],
              'standalone_secondary_lock_confirmed':lock['confirmed'],'pilot_failure':pilot['failure']},
  'remaining':'联合局有监督镜头干预且因失焦退出；不能作为完整无人值守胜利'},
 {'requirement':'不同地图/对手/鱼雷威胁','status':'insufficient_live_coverage',
  'evidence':{'pilot_maps':[list(v) for v in sorted(maps)],'enemy_kinds':dict(enemy_kinds),'torpedo_frames':torpedo_frames,
              'local_map_entries':len(catalog['maps']),'local_variant_entries':sum(len(m['variants']) for m in catalog['maps'].values()),
              'recorded_training_metrics':sum(len(m['reference_metrics']) for m in catalog['maps'].values())},
  'remaining':'资源索引不等于实战地图验证；没有真实鱼雷规避样本'},
 {'requirement':'主炮/鱼雷火控','status':'partial_live_field_evidence',
  'evidence':{'new_probe_deployed':probe['deployed'],'historical_preparation_authorizes_fire':read('output/historical-fire-preparation.json')['weapon_release_authorized'],
              'pipeline_replayed_frames':main_replay['prepared_frames'],
              'pipeline_preparation_states':main_replay['preparation_states'],
              'pipeline_missing_field_frame_counts':main_replay['missing_field_frame_counts'],
              'own_ui_bound_frames':weapon_ui['own_ui_bound_frames'],
              'ui_ready_gun_count_frames':weapon_ui['ready_gun_count_frames'],
              'main_lock_live_verified_within_training_scope':True,
              'main_lock_validation_scope':lock_review['scope'],
              'reviewed_main_lock_transitions':lock_review['reviewed_transition_count'],
              'lock_trial_frames':lock_review['snapshot_count'],
              'lock_trial_consistent_query_frames':lock_review['consistent_query_records'],
              'new_live_query_records':len(live_frames),'consistent_new_live_query_records':live_consistent,
              'auto_pause_recorded':live_query['pause_marker_present'] and live_query['snapshot_unchanged_for_seconds']>=2},
  'remaining':'弹药、炮座就绪、瞄准映射、遮挡及真实命中需要验证'},
 {'requirement':'每日三箱连续循环','status':'not_verified',
  'evidence':{'port_ocr_checks_passed':vision['passed'],'autonomous_loop_verified':vision['autonomous_loop_verified'],
              'structured_daily_synthetic_steps_passed':structured_daily['passed'],
              'structured_daily_live_verified':structured_daily['live_verified']},
  'remaining':'没有连续非对称出击、累计经验达标并自动停止的记录'}]
report={'audited_at_utc':datetime.now(timezone.utc).isoformat(),'goal_complete':False,
        'unattended_asymmetric_ready':False,'training_operations_authorized':True,'game_inputs_sent_by_audit':0,
        'historical_raw_frames_checked':frame_count,'requirements':entries,'pending_probe':probe,
        'offline_work_remaining':['装甲/地形遮挡及输出估计','策略时域衔接与风险比较','数据适配和异常恢复设计'],
        'live_validation_remaining':['新字段和单位语义','非对称变体尺寸','无干预联合战斗','多地图多对手收益','每日三箱完整循环'],
        'test_count_is_not_completion_evidence':True}
(ROOT/'output/integration-readiness-audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'goal_complete':False,'unattended_asymmetric_ready':False,'raw_frames_checked':frame_count,
                   'requirement_statuses':[(r['requirement'],r['status']) for r in entries],'probe_deployed':probe['deployed']},ensure_ascii=True))
