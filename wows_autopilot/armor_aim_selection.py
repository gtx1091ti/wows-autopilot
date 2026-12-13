"""Rank coarse main-gun references by first hull contact and AP angle response.

Scenario counts are sensitivity checks, never hit or penetration probabilities.
The supplied descent angles are assumptions; attached gun armor is not included.
"""
from math import sin,cos,radians,hypot,isfinite
from .armor_raycast import ArmorMesh
from .armor_geometry import ap_angle_result
from .coarse_aim_points import region_anchors


class ArmorAimSelector:
    def __init__(self,asset,dimensions,ammo):
        if asset.get('ship_parameter_id')!=dimensions.parameter_id or ammo.get('ammoType')!='AP':
            raise ValueError('target-bound hull geometry and AP ammunition required')
        self.mesh=ArmorMesh(asset['triangles']);self.dimensions=dimensions
        self.caliber=ammo['bulletDiametr']*1000;self.start=ammo['bulletRicochetAt'];self.always=ammo['bulletAlwaysRicochetAt']
        if not all(isfinite(v) for v in (self.caliber,self.start,self.always)) or self.caliber<=0:raise ValueError('finite shell properties required')
        self.source_hash=asset.get('resource_sha256');self.anchors=region_anchors(dimensions)

    def evaluate(self,incoming_local_xz,parts,*,descent_degrees=(0.,5.,10.,15.)):
        if not parts or len(parts)>12 or any(p not in self.anchors for p in parts):raise ValueError('known bounded candidate regions required')
        if len(incoming_local_xz)!=2 or not all(isfinite(v) for v in incoming_local_xz):raise ValueError('finite incoming local direction required')
        length=hypot(*incoming_local_xz)
        if length<1e-8 or not 1<=len(descent_degrees)<=8 or any(not isfinite(a) or not 0<=a<=45 for a in descent_degrees):
            raise ValueError('nonzero direction and bounded descent scenarios required')
        reports=[];clear={'no_angle_ricochet','overmatch_bypasses_ricochet'}
        for part in parts:
            point=tuple(v/15 for v in self.anchors[part]);scenarios=[]
            for angle in descent_degrees:
                a=radians(angle);direction=(incoming_local_xz[0]/length*cos(a),-sin(a),incoming_local_xz[1]/length*cos(a))
                origin=tuple(point[i]-100*direction[i] for i in range(3));hits=self.mesh.first_hits(origin,direction)
                contacts=[]
                for hit in hits:
                    triangle=self.mesh.triangles[hit['triangle_index']]
                    result=ap_angle_result(triangle['thickness_mm'],triangle['normal'],direction,self.caliber,self.start,self.always)
                    contacts.append(dict(result,triangle_index=hit['triangle_index'],material_key=triangle.get('material_key'),thickness_mm=triangle['thickness_mm']))
                keys={r['material_key'] for r in contacts};categories={r['category'] for r in contacts}
                category=next(iter(categories)) if len(keys)==1 and len(categories)==1 else 'ambiguous_contact' if contacts else 'no_contact'
                scenarios.append({'descent_degrees':angle,'category':category,'contacts':contacts})
            reports.append({'part':part,'scenarios':scenarios,
                'clear_angle_scenarios':sum(s['category'] in clear for s in scenarios),
                'auto_ricochet_scenarios':sum(s['category']=='angle_auto_ricochet' for s in scenarios),
                'unknown_scenarios':sum(s['category'] not in clear|{'angle_auto_ricochet','angle_possible_ricochet'} for s in scenarios)})
        return reports

    def select(self,incoming_local_xz,*,descent_degrees=(0.,5.,10.,15.)):
        reports=self.evaluate(incoming_local_xz,('upper_belt','superstructure'),descent_degrees=descent_degrees)
        # Prefer more consistently non-ricocheting references. A tied upper-belt
        # preference is policy only; this does not estimate expected damage.
        ranked=sorted(reports,key=lambda r:(r['clear_angle_scenarios'],-r['unknown_scenarios'],-r['auto_ricochet_scenarios'],r['part']=='upper_belt'),reverse=True)
        best=ranked[0]
        return {'selected_part':best['part'] if best['clear_angle_scenarios'] else None,'candidates':reports,
            'target_parameter_id':self.dimensions.parameter_id,'hull_source_sha256':self.source_hash,
            'caliber_mm':self.caliber,'descent_is_scenario_assumption':True,'model_to_native_scale_assumed':1.,
            'waterline_model_y_assumed':0.,'mounted_gun_occlusion_included':False,
            'probability_or_damage_estimate':False,'weapon_release_authorized':False}
