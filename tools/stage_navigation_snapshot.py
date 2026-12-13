"""Freeze a staged navigation experiment's code, model and map assets."""
import argparse,json,shutil
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.run_director_training import SOURCE,source_hashes
from wows_autopilot.battle_archive import snapshot_sources,snapshot_installed_probe
from wows_autopilot.control_envelope import TrajectoryErrorEnvelope


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--candidate',type=Path,required=True)
    p.add_argument('--program',choices=('route_training_v1','heading_envelope_v1'),default='route_training_v1')
    p.add_argument('--map',required=True);p.add_argument('--route',default='east_hook');p.add_argument('--gear',type=int,default=2)
    p.add_argument('--distance',type=float,default=15.);p.add_argument('--catalog-dir',type=Path,default=ROOT/'output/navigation-route-catalog-hull')
    p.add_argument('--narrow-proxy',action='store_true');p.add_argument('--transit-gear',type=int);p.add_argument('--smooth-route',action='store_true')
    p.add_argument('--trajectory-envelope',type=Path);args=p.parse_args()
    plan=json.loads((ROOT/'output/fire-control-live-trial-plan.json').read_text(encoding='utf8'))
    folder=ROOT/'evidence/telemetry/trials'/plan['capture_id'];folder.mkdir(exist_ok=True)
    if (folder/'source-snapshot').exists() or (folder/'installed-probe').exists():
        raise ValueError('experiment sources already frozen; cancel the unused stage and create a fresh capture')
    used=json.loads((SOURCE/'capture-used.json').read_text(encoding='utf8')) if (SOURCE/'capture-used.json').exists() else {}
    if used.get('id')==plan['capture_id'] or (SOURCE/('journal-'+plan['capture_id']+'-status.json')).exists() or any(folder.glob('*.jsonl')):
        raise ValueError('cannot replace sources or design after capture/runner has begun')
    # Source refresh is allowed only while the already authorized experiment
    # remains unused. Capture identity, budgets and authorization stay intact.
    previous=folder/'pre-navigation-freeze-plan.json'
    if not previous.exists():shutil.copy2(ROOT/'output/fire-control-live-trial-plan.json',previous)
    plan['runtime_source_hashes']=source_hashes()
    (ROOT/'output/fire-control-live-trial-plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
    catalog=(args.catalog_dir/(args.map+'.json')).resolve()
    paths=list(source_hashes())+['tools/run_navigation_calibration.py','tools/watch_navigation_calibration.py',
        'tools/build_navigation_route_catalog.py','tools/stage_navigation_snapshot.py','output/live-motion-profile.json',
        'assets/maps/13699633/static-map-dimensions.json',args.candidate.resolve().relative_to(ROOT).as_posix()]
    if args.program=='route_training_v1':paths.append(catalog.relative_to(ROOT).as_posix())
    elif args.trajectory_envelope:raise ValueError('route envelope is not a heading-trial constraint')
    paths += [p.relative_to(ROOT).as_posix() for p in (ROOT/'assets/maps/13699633'/args.map).iterdir() if p.is_file()]
    candidate=json.loads(args.candidate.read_text(encoding='utf8'))
    for review in (candidate.get('control_validation') or {}).get('source_reviews',[]):
        source=Path(review['path']).resolve()
        import hashlib
        if hashlib.sha256(source.read_bytes()).hexdigest()!=review['sha256']:raise ValueError('control validation evidence changed')
        paths.append(source.relative_to(ROOT).as_posix())
    if args.trajectory_envelope:
        TrajectoryErrorEnvelope(json.loads(args.trajectory_envelope.read_text(encoding='utf8')),candidate)
        paths.append(args.trajectory_envelope.resolve().relative_to(ROOT).as_posix())
    if candidate.get('actuator'):
        profile=json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8'))
        parameter=ROOT/'assets/parameters'/profile['build']/(profile['ship_parameter']+'.json')
        import hashlib
        if hashlib.sha256(parameter.read_bytes()).hexdigest()!=candidate['actuator']['parameter_file_sha256']:
            raise ValueError('actuator parameter source hash changed')
        paths.append(parameter.relative_to(ROOT).as_posix())
    snapshot_sources(ROOT,folder,paths);snapshot_installed_probe(SOURCE,folder,plan)
    shutil.copy2(args.candidate,folder/'frozen-candidate-kinematics.json')
    if args.trajectory_envelope:shutil.copy2(args.trajectory_envelope,folder/'frozen-trajectory-envelope.json')
    (folder/'validation-design.json').write_text(json.dumps({'program':args.program,'map':args.map,'route':args.route if args.program=='route_training_v1' else None,
        'heading_cases':[[1,180],[4,-180],[-1,90]] if args.program=='heading_envelope_v1' else None,
        'heading_transit_seconds':75. if args.program=='heading_envelope_v1' else None,
        'gear':args.gear,'distance_cap_km':args.distance,'native_inputs':'W/S/Q/E plus P only; no in-game autopilot',
        'narrow_proxy':args.narrow_proxy,'transit_gear':args.transit_gear,'smooth_reference':args.smooth_route,
        'trajectory_uncertainty_enforced':bool(args.trajectory_envelope),
        'source_bound_live_crop_required':True,'terrain_is_conservative_raster_proxy':True,
        'candidate_frozen_before_battle':True},indent=2),encoding='utf8')
    print(json.dumps({'capture_id':plan['capture_id'],'frozen_sources':len(set(paths)),'folder':str(folder)}))


if __name__=='__main__':main()
