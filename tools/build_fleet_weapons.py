"""Cross-check local batteries, compile the runtime geometry and AP trajectories.

Training-derived gun pivot heights (metres, median above sea). Napoli B is
checked for identical guns, hull geometry and ammunition before sharing the curve.
The client remains the source of actual time-to-reticle and turret readiness.
"""
import argparse,hashlib,json,math,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.ship_identity import (PORT_SHIPS,SCHLIEFFEN,VON_ZUCKERHOFF,
                                         LIBERTAD,NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE,KNIFE_SHIPS)
from wows_autopilot.firing_arcs import available
from wows_autopilot.gameparams import decode_parameters,plain
from tools.build_fleet_catalog import save,take,BUILD
from tools.fit_shell_arcs import fly

HEIGHT={LIBERTAD:18.09,NAPOLI:16.857,NAPOLI_B:16.857,LATOUCHE_TREVILLE:18.075}
SHELL=('id','name','ammoType','bulletDiametr','bulletSpeed','bulletMass',
       'bulletAirDrag','bulletRicochetAt','bulletAlwaysRicochetAt','alphaDamage','bulletKrupp')


def table(ammo,h0,other):
    # Compute a separate physical curve. Do not carry over any Schlieffen-only
    # close-range visual adjustment or call its empirical flight fit.
    v0,mass,caliber,drag=(ammo[k]for k in ('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag'))
    for k in ('bulletSpeed','bulletMass','bulletAirDrag','bulletDiametr'):
        if not math.isclose(ammo[k],other[k],abs_tol=1e-6):raise ValueError('shell discrepancy '+k)
    f=np.linspace(0,1,51)
    args=(h0,9.8,1.,v0,mass,caliber,drag)
    probes=np.arange(-2.,27.,.025);dist=fly(probes,*args)
    ranges=np.r_[np.arange(20,120)/20,np.arange(6,26.01,.25)]
    angles=np.interp(ranges*1000,dist,probes)
    check,heights,seconds=fly(angles,*args,fractions=f)
    if np.max(abs(check-ranges*1000))>1.:raise ValueError('table inversion failed')
    heights[:,-1]=0.
    estimated=seconds/2.75
    reference=np.asarray(other['TRAJECTORY']['flightTime'][1:26])
    error=abs(np.interp(np.arange(1,26),ranges,estimated)-reference)
    if max(error)>.20:raise ValueError('trajectory reference time discrepancy '+str(max(error)))
    return dict(schema=1,build=BUILD,ammo_id=ammo['id'],gun_height_m=h0,
                shell=dict(speed_m_s=v0,mass_kg=mass,caliber_m=caliber,air_drag=drag),
                fit=dict(gravity_m_s2=9.8,drag_multiplier=1.,source='GameParams, RK4'),
                flight_fit=dict(source='integrated flight / 2.75, Ship Tool time cross-check',
                                max_abs_seconds=round(float(max(error)),4),live_verified=False),
                near_display=dict(source='physical curve, no empirical camera correction',live_verified=False),
                rangesKm=np.round(ranges,3).tolist(),fractions=np.round(f,3).tolist(),
                elevationDeg=np.round(angles,4).tolist(),flightSeconds=np.round(estimated,4).tolist(),
                heightsM=np.round(heights,2).tolist())


def mounts(ship,reference,component):
    result=[]
    ref=reference.get(component) or {}
    for key,item in ship.get(component,{}).items():
        if not key.startswith('HP_') or not isinstance(item,dict) or not item.get('ammoList'):continue
        control={**ref.get('COMMON',{}),**ref[key]}
        for field in ('horizSector','deadZone','position'):
            if field=='position' and component=='A_ATBA':continue
            if control.get(field)!=item[field]:raise ValueError((key,field,item[field],control.get(field)))
        base=reference['A_Hull']['ANGLES'][key]
        result.append(dict(hardpoint=key,position=item.get('position'),base=base,
                    sector=item['horizSector'],dead=item['deadZone'],barrels=int(item['numBarrels']),
                    reload=item['shotDelay'],rotation=item['rotationSpeed'][0],ammo=item['ammoList']))
    return sorted(result,key=lambda m:int(m['hardpoint'].rsplit('_',1)[1]))


def secondary(profile,refs,gp):
    physical=[]
    for m in profile:
        key=m['ammo'][0];alpha=gp[key].alphaDamage
        nominal=m['barrels']*alpha/m['reload']
        physical.append(dict(id=m['hardpoint'],baseDegrees=m['base'],sectorDegrees=m['sector'],
                    deadZonesDegrees=m['dead'],barrels=m['barrels'],reloadSeconds=m['reload'],
                    ammoName=key,ammoAlpha=alpha,nominalAlphaPerSecond=nominal))
    limits=sorted({(m['base']+x)%360 for m in profile for pair in [m['sector'],*m['dead']] for x in pair})
    angles=limits+[(a+b)/2 for a,b in zip(limits,limits[1:]+[limits[0]+360])]
    peak=max(sum(phy['nominalAlphaPerSecond']for m,phy in zip(profile,physical)
                 if available(angle,dict(horizSector=m['sector'],deadZone=m['dead']),m['base']))for angle in angles)
    if not peak>0:raise ValueError('empty battery')
    for m in physical:m['weight']=m['nominalAlphaPerSecond']/peak
    return dict(schema=1,parameterId=refs['id'],shipName=refs['name'],build=BUILD,fullSideReference=peak,
        totalPhysicalFraction=sum(m['weight']for m in physical),
        totalPhysicalNominalAlphaPerSecond=sum(m['nominalAlphaPerSecond']for m in physical),mounts=physical)


def knife_battery(parameter, gp, reference_hash, source_hash):
    # Use the dual-checked hardpoints, including the four independent HUD
    # positions. No invented secondary coverage, ballistic table or reload ACK.
    data=json.loads((ROOT/'experiments/destroyers/catalog.json').read_bytes())
    if (data['build']!=BUILD or data['source_sha256']!=source_hash or
            data['sector_reference']['sha256']!=reference_hash):
        raise ValueError('unbound destroyer data')
    item=data['ships'][str(parameter)]
    if item['role']!='knife_destroyer' or gp[item['name']].id!=parameter:
        raise ValueError('invalid knife hull')
    kit,=item['torpedoes'].values()
    main=[dict(m,position=m['hud_xy']) for m in item['main']['mounts']]
    shells={gp[key].ammoType:take(gp[key],SHELL) for key in main[0]['ammo']}
    tubes=[]
    for m in kit['mounts']:
        code,=m['ammo']
        torp=gp[code]
        if torp.id!=kit['ammo_id'] or torp.speed!=kit['speed_kn']:
            raise ValueError('unbound torpedo')
        side=1 if m['reference_xy'][0]>0 else -1
        active=[a for a in range(180) if available(side*(a+.5),
              dict(horizSector=m['sector'],deadZone=m['dead']),m['base'])]
        if not active or len(active)!=max(active)-min(active)+1:
            raise ValueError('non-contiguous DD arc')
        tubes.append(dict(m,position=m['hud_xy'],side=side,arc=[min(active),max(active)+1],
            angles=m['fan_values_deg'],projectile=take(torp,('name','id','alphaDamage','damage','speed','maxDist','armingTime','uwCritical'))))
    if [sum(m['side']==s for m in tubes) for s in (-1,1)]!=[2,2]:
        raise ValueError('two triple racks per side required')
    return dict(parameter_id=parameter,name=item['name'],main=main,shells=shells,
        secondary=dict(schema=1,parameterId=parameter,build=BUILD,mounts=[],fullSideReference=0),
        torpedo=tubes,torpedo_range_km=kit['range_km'],instruction=None,shell_table=None)


def knife_evidence(reference_hash, source_hash):
    source=json.loads((ROOT/'experiments/destroyers/catalog.json').read_bytes())
    if (source['build']!=BUILD or source['schema']!=1 or source['source_sha256']!=source_hash
            or source['sector_reference']['sha256']!=reference_hash):
        raise ValueError('knife configuration does not belong to this catalogue')
    return {k:source[k] for k in ('build','schema','source_sha256','effects','waterlines')}


def compile_weapons(path):
    resources=ROOT/'assets/parameters'/BUILD
    raw=(resources/'GameParams.pickle').read_bytes()
    gp=decode_parameters(raw)
    reference=path.read_bytes();ref=json.loads(reference)
    if not ref['VERSION'].endswith('15.11'):raise ValueError('client versions differ')
    ships={};curves={}
    for parameter in PORT_SHIPS:
        if parameter in KNIFE_SHIPS:
            ships[str(parameter)]=knife_battery(parameter,gp,hashlib.sha256(reference).hexdigest(),
                                                hashlib.sha256(raw).hexdigest())
            continue
        rs,=[s for s in ref['Ship'] if s['id']==parameter]
        ship=plain(gp[rs['name']])
        if ship['id']!=parameter:raise ValueError('reference hull mismatch')
        main=mounts(ship,rs,'A_Artillery')
        aux=mounts(ship,rs,'A_ATBA')
        tubes=mounts(ship,rs,'A_Torpedoes')
        if any(m['ammo']!=main[0]['ammo'] for m in main):raise ValueError('mixed battery')
        shells={gp[key].ammoType:take(gp[key],SHELL)for key in main[0]['ammo']}
        ap=shells['AP']
        if tubes:
            for tube in tubes:
                key,=tube['ammo'];torp=gp[key]
                sign=-1 if tube['position'][1]==2 else 1
                mask=[available(sign*(angle+.5),dict(horizSector=tube['sector'],deadZone=tube['dead']),
                                tube['base']) for angle in range(180)]
                active=[i for i,b in enumerate(mask) if b]
                if len(active)!=max(active)-min(active)+1:raise ValueError('discontinuous torpedo sector')
                tube['arc']=[min(active),max(active)+1]
                tube['angles']=plain(ship['A_Torpedoes'][tube['hardpoint']]['torpedoAngles'])
                tube['projectile']=take(torp,('name','id','alphaDamage','damage','speed','maxDist','armingTime','uwCritical'))
        for shell in shells.values():
            if shell['id']==4171219760 or shell['id'] in curves:continue
            other,=[p for p in ref['Projectile'] if p['name']==shell['name']]
            curves[shell['id']]=table(shell,HEIGHT.get(parameter,18.838500380516052),other)
        instruction=(ship.get('A_Specials') or {}).get('RageMode')
        if bool(instruction)!=(parameter in (LIBERTAD,LATOUCHE_TREVILLE)):
            raise ValueError('combat instruction availability changed')
        if instruction:
            instruction={k:instruction[k] for k in ('rageModeName','isAutoUsage','boostDuration','modifiers')}
            if instruction['isAutoUsage'] or instruction['boostDuration']<=0:
                raise ValueError('review manual instruction')
        ships[str(parameter)]=dict(parameter_id=parameter,name=rs['name'],main=main,instruction=instruction,
            secondary=secondary(aux,rs,gp),torpedo=tubes,shells=shells,
            shell_table=('main-ap-arcs' if ap['id']==4171219760 else str(ap['id']))+'.json')
    a,b=ships[str(NAPOLI)],ships[str(NAPOLI_B)]
    if any(a[k]!=b[k] for k in ('main','shells','torpedo')) or a['secondary']['mounts']!=b['secondary']['mounts']:
        raise ValueError('Napoli variants differ')
    for i,x in curves.items():save(ROOT/'assets/ballistics'/BUILD/(str(i)+'.json'),x)
    result=dict(build=BUILD,schema=1,source_sha256=hashlib.sha256(raw).hexdigest(),
                sector_reference=dict(url='https://shiptool.st/api/data',version=ref['VERSION'],
                                      sha256=hashlib.sha256(reference).hexdigest()),ships=ships)
    save(ROOT/'assets/fleet/knife.json',knife_evidence(result['sector_reference']['sha256'],result['source_sha256']))
    save(ROOT/'assets/fleet/weapons.json',result)
    for k,b in ships.items():
        print(k,b['name'],len(b['main']),len(b['secondary']['mounts']),len(b['torpedo']),b['shell_table'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference',type=Path)
    compile_weapons(parser.parse_args().reference)
