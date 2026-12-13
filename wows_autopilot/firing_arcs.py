"""Horizontal firing sectors in ship coordinates; not a hit probability model."""
def inside(angle,start,end,full_if_equal=False):
    if start==end:return full_if_equal
    return (angle-start)%360 <= (end-start)%360

def available(relative_bearing,mount,base_angle):
    local=(relative_bearing-base_angle)%360
    if not inside(local,*mount['horizSector'],full_if_equal=True):return False
    return not any(inside(local,*zone) for zone in mount.get('deadZone',[]))

def coverage(ship,ammunition,orientations,bearing,component):
    active=[];barrels=0;alpha_per_second=0
    for name,mount in ship[component].items():
        if not name.startswith('HP_') or not isinstance(mount,dict) or not mount.get('ammoList'):continue
        if name not in orientations:raise ValueError('missing mount orientation: '+name)
        if available(bearing,mount,orientations[name]):
            active.append(name);barrels+=mount['numBarrels']
            ammo=ammunition[mount['ammoList'][0]]
            alpha_per_second+=mount['numBarrels']*ammo['alphaDamage']/mount['shotDelay']
    return {'mounts':active,'barrels':barrels,'nominal_alpha_per_second':alpha_per_second}


def compile_envelope(bundle,reference):
    """Compile a conservative 0.5-degree LUT after validating source identity."""
    if bundle['parameter_id']!=reference['id']:raise ValueError('orientation reference belongs to another ship')
    ship=bundle['raw_ship'];orientations=reference['A_Hull']['ANGLES'];rows=[]
    for component in ('A_ATBA','A_Artillery'):
        for key,mount in ship[component].items():
            if key.startswith('HP_') and isinstance(mount,dict) and mount.get('ammoList'):
                if key not in orientations:raise ValueError('missing mount orientation')
                for field in ('horizSector','deadZone'):
                    if reference[component][key][field]!=mount[field]:raise ValueError('reference/local firing sector mismatch')
    for i in range(720):
        secondary=coverage(ship,bundle['ammunition'],orientations,i*.5,'A_ATBA')
        main=coverage(ship,bundle['ammunition'],orientations,i*.5,'A_Artillery')
        rows.append((secondary['nominal_alpha_per_second'],main['barrels']))
    peak=max(r[0] for r in rows);main_peak=max(r[1] for r in rows)
    return {'build':bundle['build'],'parameter_id':bundle['parameter_id'],'resolution_degrees':.5,
            'secondary_fraction':[r[0]/peak for r in rows],'main_fraction':[r[1]/main_peak for r in rows],
            'meaning':'horizontal nominal firing access, not expected damage or aiming readiness',
            'orientation_source':'https://shiptool.st/api/data','live_verified':False}


class FiringEnvelope:
    def __init__(self,data):
        self.data=data;self.resolution=data['resolution_degrees']
        count=round(360/self.resolution)
        if len(data['secondary_fraction'])!=count or len(data['main_fraction'])!=count:raise ValueError('invalid angular table')

    def at(self,bearing):
        cell=(bearing%360)/self.resolution;left=int(cell);right=(left+1)%len(self.data['secondary_fraction'])
        # Use the lower neighboring value at unresolved sector boundaries.
        return {'secondary':min(self.data['secondary_fraction'][left],self.data['secondary_fraction'][right]),
                'main':min(self.data['main_fraction'][left],self.data['main_fraction'][right])}
