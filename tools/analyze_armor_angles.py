"""Sample first hull surfaces, not hit probability or expected incoming damage."""
import json,sys,time,hashlib
from pathlib import Path
from collections import Counter
from math import sin,cos,radians
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.armor_geometry import ap_angle_result
from wows_autopilot.armor_raycast import ArmorMesh,dot,cross,unit


def analyze(mesh,bearing,descent,columns=48,rows=24,waterline=0):
    a,b=radians(bearing),radians(descent)
    direction=(-sin(a)*cos(b),-sin(b),-cos(a)*cos(b));side=(cos(a),0,-sin(a));up=cross(side,direction)
    vertices=[p for t in mesh.triangles for p in t['vertices']]
    above=[p for p in vertices if p[1]>=waterline]
    xs=[dot(p,side) for p in above];ys=[dot(p,up) for p in above]
    near=min(dot(p,direction) for p in vertices)-1
    xmin,xmax=min(xs),max(xs);ymin,ymax=min(ys),max(ys)
    cell_area=(xmax-xmin)*(ymax-ymin)/(columns*rows)
    outcomes=Counter();thicknesses=Counter();by_caliber={str(c):Counter() for c in (380,406,460)}
    normal_disagreement=Counter();examples={}
    for row in range(rows):
        for column in range(columns):
            x=xmin+(column+.5)*(xmax-xmin)/columns;y=ymin+(row+.5)*(ymax-ymin)/rows
            origin=tuple(x*side[i]+y*up[i]+near*direction[i] for i in range(3))
            hits=mesh.first_hits(origin,direction)
            if not hits:outcomes['no_geometry_contact']+=1;continue
            if any(h['position'][1]<waterline for h in hits):outcomes['below_assumed_waterline']+=1;continue
            # Coincident copies with the same material key are one contact.
            identities={mesh.triangles[h['triangle_index']]['material_key'] for h in hits}
            if len(identities)>1:outcomes['ambiguous_coincident_materials']+=1;continue
            hit=hits[0];triangle=mesh.triangles[hit['triangle_index']];thickness=triangle['thickness_mm']
            if thickness is None:outcomes['unknown_thickness']+=1;continue
            if thickness==0:outcomes['zero_thickness_first_surface']+=1;continue
            outcomes['positive_thickness_first_surface']+=1;thicknesses[str(thickness)]+=1
            blended=tuple(sum(weight*n[i] for weight,n in zip(hit['barycentric'],triangle['packed_normals'])) for i in range(3))
            packed_normal=unit(blended)
            for caliber in (380,406,460):
                results=[ap_angle_result(thickness,mesh.triangles[h['triangle_index']]['normal'],direction,caliber) for h in hits]
                categories={r['category'] for r in results}
                # At a shared edge, different face normals need not imply the
                # same angle. Do not pick the more favorable classification.
                category=next(iter(categories)) if len(categories)==1 else 'ambiguous_edge_normal'
                by_caliber[str(caliber)][category]+=1
                smooth=ap_angle_result(thickness,packed_normal,direction,caliber)['category']
                if smooth!=category:normal_disagreement[str(caliber)]+=1
                if category=='overmatch_bypasses_ricochet' and str(caliber) not in examples:
                    examples[str(caliber)]={'triangle_index':hit['triangle_index'],'material_key':triangle['material_key'],
                                             'thickness_mm':thickness,'position_model_units':hit['position']}
    return {'bearing_from_bow_degrees':bearing,'descent_degrees':descent,'sample_grid':[columns,rows],
            'ray_count':columns*rows,'outcome_counts':dict(outcomes),'first_plate_thickness_counts':dict(thicknesses),
            'flat_normal_classification_counts':{c:dict(v) for c,v in by_caliber.items()},
            'packed_vs_flat_normal_classification_disagreements':dict(normal_disagreement),
            'projected_cell_area_model_units_squared':cell_area,'overmatch_examples':examples}


def main():
    path=ROOT/'assets/armor/13699633/schlieffen-hull-armor.json';raw=path.read_bytes();asset=json.loads(raw)
    start=time.perf_counter();mesh=ArmorMesh(asset['triangles'])
    cases=[(a,3) for a in (0,20,30,35,55,90,150,180)]+[(30,15),(35,15),(30,30)]
    results=[]
    for bearing,descent in cases:
        result=analyze(mesh,bearing,descent);results.append(result)
        print(json.dumps({'bearing':bearing,'descent':descent,'outcomes':result['outcome_counts']},ensure_ascii=True),flush=True)
    # A denser sample reports discretization sensitivity; it is not statistical
    # confidence or a replacement for live armor/aim-distribution validation.
    fine=analyze(mesh,30,3,96,48)
    main_angles=json.loads((ROOT/'output/schlieffen-engagement-angles.json').read_text())
    report={'ship_parameter_id':asset['ship_parameter_id'],'build':asset['build'],
            'geometry_source_sha256':asset['resource_sha256'],'input_asset_sha256':hashlib.sha256(raw).hexdigest(),
            'triangle_count':len(mesh.triangles),'cases':results,'resolution_sensitivity_case':fine,
            'firing_arc_reference_rows':main_angles['rows'],
            'elapsed_seconds':time.perf_counter()-start,'game_inputs_sent':0,'live_verified':False,
            'assumptions':{'waterline_y_model_units':0,'waterline_live_verified':False,
                           'impact_path':'local straight tangent; descent is a scenario parameter, not inferred from range',
                           'ammo':'generic 380/406/460mm AP with 45/60 degree ricochet angles',
                           'normal':'flat face used; interpolated packed normal sensitivity also reported',
                           'sampling':'uniform projected bounding rectangle cell centers; no dispersion or aim distribution'},
            'sources':['local build 13699633 hull geometry and GameParams armor keys',
                       'https://github.com/landaire/wows-toolkit/blob/31d011a5f1449a6bc3d7badbd72509bfd1516da4/crates/wowsunpack/src/models/geometry.rs',
                       'https://wiki.worldofwarships.com/Ship:Armor_Penetration'],
            'limitations':['sample fractions are not hit probability, damage probability, or survival probability',
                           'fixed hull only; rotating gun models and their occlusion are absent',
                           'first positive plate can be followed by other plates; overmatch here does not prove hull/citadel damage',
                           'zero/unknown front surfaces stop classification rather than being silently skipped',
                           'water interaction, fuse, remaining penetration, normalization, internal armor and damage saturation not simulated',
                           'no whole-ship safe angle or guaranteed ricochet conclusion is supported']}
    (ROOT/'output/schlieffen-first-surface-angles.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'cases':len(results),'elapsed_seconds':report['elapsed_seconds'],'game_inputs_sent':0}))


if __name__=='__main__':main()
