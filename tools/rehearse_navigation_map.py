"""Offline map-proxy review: real assets, explicitly separated scale evidence."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from math import hypot
from pathlib import Path
import sys
import time
from types import SimpleNamespace as NS

import numpy
import PIL
import scipy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.map_scale import MapScaleEstimator
from wows_autopilot.static_map_dimensions import StaticMapDimensions
from wows_autopilot import static_navigation_map as adapter_module


def synthetic_static_frame(name, *, ratio=1., margin=(0.,0.)):
    """Real asset/table, explicit synthetic current-frame crop and own position."""
    map_name='IDS_SPACES/'+name.upper()
    frame={'schema':2,'battle_started':True,'game_version':'15,11,0,13699633',
        'session':'offline-static-navigation-fixture','battle_serial':1,'sequence':10,'game_clock':100.,
        'utc':'2026-12-05 12:00:00.000000','components':{'global':{
            'battleInfo':[{'data':{'mapName':map_name,'scenario':'synthetic_geometry_only','battleType':'TrainingBattle'}}],
            'minimap':[{'entity_id':99,'data':{}}],
            'mapBorder':[{'entity_id':99,'data':{'ratio':ratio,'relativeMargin':{'x':margin[0],'y':margin[1]}}}]}}}
    proof=StaticMapDimensions(ROOT).resolve(map_name,frame=frame)
    proof.update(method='static_map_current_frame_dimensions',
        map_key=[frame['session'],1,frame['game_version'],map_name,'synthetic_geometry_only'])
    world=NS(source_session=frame['session'],battle_serial=1,sequence=10,game_clock=100.,
        map_name=map_name,mode='TrainingBattle',map_width_km=proof['width_km'],map_height_km=proof['height_km'],
        map_calibration=proof,ships=[NS(own=True,alive=True,map_xy=(.5,.85))])
    return world,frame


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    began=time.perf_counter()
    builder=WorldBuilder();source=ROOT/'evidence/telemetry/integrated-combat-frames.jsonl';frames=0
    with source.open(encoding='utf8') as stream:
        for line in stream:
            frame=json.loads(line);world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc));frames+=1
    proof=builder.map_scale.solve(False)
    ocean_world=replace(world,map_width_km=proof['width_km'],map_height_km=proof['height_km'],map_calibration=proof)
    ocean=adapter_module.StaticNavigationMapAdapter(ROOT).build_map(ocean_world,frame)
    ocean_record={'scope':'Real archived Ocean frame with an independently re-solved two-axis distance calibration; no square prior.',
        'frame_source':str(source.relative_to(ROOT)),'source_sha256':digest(source),'frames_processed':frames,
        'source_sequence':frame['sequence'],'calibration':proof,'adapter':ocean}
    north_path=ROOT/'evidence/telemetry/north-full-response.json';north=json.loads(north_path.read_text(encoding='utf8'))
    initial=north['initial'];estimator=MapScaleEstimator()
    for row in north['samples']:
        dx=row['map_xy']['x']-initial['map_xy']['x'];dy=row['map_xy']['y']-initial['map_xy']['y']
        distance=hypot(row['position']['x']-initial['position']['x'],row['position']['z']-initial['position']['z'])*row['native_unit_km']
        estimator.add(tuple(north['context']),row['sequence'],dx,dy,distance)
    north_proof=estimator.solve(False)
    stopped=[r for r in north['samples'] if abs(r['speed'])<.05]
    endpoint_axes=[]
    for row in stopped[1:]:
        a=stopped[0];mx=row['map_xy']['x']-a['map_xy']['x'];my=row['map_xy']['y']-a['map_xy']['y']
        if abs(mx)>.001 and abs(my)>.001:
            endpoint_axes.append({'source_sequence':row['sequence'],
                'width_from_x_km':(row['position']['x']-a['position']['x'])*row['native_unit_km']/mx,
                'height_from_z_km':-(row['position']['z']-a['position']['z'])*row['native_unit_km']/my})
    synthetic=[]
    for name in ('00_CO_ocean','15_NE_north','17_NA_fault_line'):
        fixture_world,fixture_frame=synthetic_static_frame(name)
        started=time.perf_counter()
        result=adapter_module.StaticNavigationMapAdapter(ROOT).build_map(fixture_world,fixture_frame)
        synthetic.append({'map_asset':name,'synthetic_world_and_frame':True,
            'dimensions_from_source_bound_static_table':True,'new_live_acceptance':False,
            'metric_dimensions_km':[fixture_world.map_width_km,fixture_world.map_height_km],
            'runtime_seconds':time.perf_counter()-started,'result':result})
    report={'scope':'Production adapter evaluated offline; synthetic crop/own positions are not live map acceptance.',
        'module_sha256':digest(ROOT/'wows_autopilot/static_navigation_map.py'),
        'static_table_sha256':digest(ROOT/'assets/maps/13699633/static-map-dimensions.json'),
        'host_or_game_execution_performed_by_this_tool':False,'native_inputs':0,
        'actual_ocean_recorded_example':ocean_record,
        'north_historical_axis_analysis':{'source':str(north_path.relative_to(ROOT)),'sha256':digest(north_path),
            'distance_constraint_solution':north_proof,'stopped_endpoint_axis_candidates':endpoint_axes,
            'fresh_full_frame_drawRect_from_this_same_context_available_in_this_tool':False,
            'acceptance':'Historical calibration evidence only. Not retagged as the other North endpoint capture or as an asymmetric-mode calibration.'},
        'faultline_metric_acceptance':{'source_bound_static_current_frame_method_supported':True,
            'fresh_runtime_independent_measurement_established_by_this_tool':False,
            'terrain_alpha_iou_is_metric_size_proof':False,
            'note':'The 42x42 nominal extent comes from the versioned static source, with identity crop supplied by the synthetic frame; terrain/alpha IoU is not used as metric evidence.'},
        'synthetic_fixture_cases':synthetic,
        'environment':{'python':sys.version.split()[0],'numpy':numpy.__version__,'pillow':PIL.__version__,'scipy':scipy.__version__},
        'elapsed_seconds':time.perf_counter()-began,
        'integration_contract':['Use public_map only when usable_for_local_navigation is true.',
            'Bind the map once per calibrated battle. Do not silently replace geometry or dimensions during a Director instance.',
            'Keep the report and all uncertainty flags alongside the checked_public_map subset; that validator strips extra fields.',
            'Navigation-only alpha circles must not become verified collision terrain, island heights, or permission to fire over/through islands.',
            'Review circle count/planner latency and unresolved passages before treating a new map as accepted.'],
        'not_claimed':['Exact engine collision bounds','All channels navigable','Global water connectivity','Island height or over-island ballistic clearance',
            'Any new client operation','Live North/FaultLine/asymmetric map acceptance']}
    path=ROOT/'output/navigation-map-review.json';path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'ocean_recorded_state':ocean['state'],'ocean_independent_dimensions':[proof['width_km'],proof['height_km']],
        'fixtures':[{'map':x['map_asset'],'state':x['result']['state'],'circles':x['result']['report'].get('obstacle_count'),
                    'all_land_covered':(x['result']['report'].get('coverage') or {}).get('all_land_pixel_rectangles_covered'),
                    'unresolved_passage':(x['result']['report'].get('connectivity') or {}).get('passage_connectivity_unknown')}
                    for x in synthetic],'output':str(path),'native_inputs':0}))


if __name__=='__main__':main()
