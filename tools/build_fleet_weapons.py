"""Cross-check local batteries, compile the runtime geometry and AP trajectories.

Training-derived gun pivot heights (metres, median above sea). Napoli B is
checked for identical guns, hull geometry and ammunition before sharing the curve.
The client remains the source of actual time-to-reticle and turret readiness.
"""
import argparse,hashlib,json,math,sys
from statistics import median
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.ship_identity import (PORT_SHIPS,SCHLIEFFEN,VON_ZUCKERHOFF,KLEBER,
                                         LIBERTAD,NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE,
                                         KNIFE_SHIPS,GUNBOATS,MODULE_FLEET,PAN_AMERICAN_BATTLESHIPS)
from wows_autopilot.firing_arcs import available
from wows_autopilot.gameparams import decode_parameters,plain
from tools.build_fleet_catalog import save,take,BUILD
from tools.fit_shell_arcs import fly

HEIGHT={LIBERTAD:18.09,NAPOLI:16.857,NAPOLI_B:16.857,LATOUCHE_TREVILLE:18.075}
SHELL=('id','name','ammoType','bulletDiametr','bulletSpeed','bulletMass',
       'bulletAirDrag','bulletRicochetAt','bulletAlwaysRicochetAt','alphaDamage','bulletKrupp')


def table(ammo,h0,other,*,destroyer=False):
    # Compute a separate physical curve. Do not carry over any Schlieffen-only
    # close-range visual adjustment or call its empirical flight fit.
    v0,mass,caliber,drag=(ammo[k]for k in ('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag'))
    for k in ('bulletSpeed','bulletMass','bulletAirDrag','bulletDiametr'):
        if not math.isclose(ammo[k],other[k],abs_tol=1e-6):raise ValueError('shell discrepancy '+k)
    f=np.linspace(0,1,51)
    args=(h0,9.8,1.,v0,mass,caliber,drag)
    # The short-range DD projectiles need higher elevations. Do not
    # extrapolate beyond the last independently tabulated kilometre.
    limit=min(26,len(other['TRAJECTORY']['flightTime'])-1) if destroyer else 26
    probes=np.arange(-2.,40. if destroyer else 27.,.025);dist=fly(probes,*args)
    if limit<6 or not np.all(np.diff(dist)>0):raise ValueError('invalid direct-fire envelope')
    ranges=np.r_[np.arange(20,120)/20,np.arange(6,limit+.01,.25)]
    angles=np.interp(ranges*1000,dist,probes)
    check,heights,seconds=fly(angles,*args,fractions=f)
    if np.max(abs(check-ranges*1000))>1.:raise ValueError('table inversion failed')
    heights[:,-1]=0.
    estimated=seconds/2.75
    reference=np.asarray(other['TRAJECTORY']['flightTime'][1:min(25,limit)+1])
    error=abs(np.interp(np.arange(1,len(reference)+1),ranges,estimated)-reference)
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


def mounts(ship,reference,component,hull='A_Hull'):
    result=[]
    ref=reference.get(component) or {}
    for key,item in ship.get(component,{}).items():
        if not key.startswith('HP_') or not isinstance(item,dict) or not item.get('ammoList'):continue
        control={**ref.get('COMMON',{}),**ref[key]}
        for field in ('horizSector','deadZone','position'):
            if field=='position' and component.endswith('_ATBA'):continue
            if control.get(field)!=item[field]:raise ValueError((key,field,item[field],control.get(field)))
        base=reference[hull]['ANGLES'][key]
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
    # positions. No invented secondary coverage or reload ACK.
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
        torpedo=tubes,torpedo_range_km=kit['range_km'],instruction=None,shell_table=str(shells['AP']['id'])+'.json')


def knife_curves(battery,ref):
    pid=battery['parameter_id']
    spec,=[s for s in ref['Ship'] if s['id']==pid and s['name']==battery['name']]
    hull=spec['A_Hull']
    if pid in KNIFE_SHIPS:
        # Same three-dimensional barrel origins are required before sharing
        # the measured height. Launchers are compiled separately per ship.
        base,=[s for s in ref['Ship'] if s['id']==KLEBER]
        if (pid!=KLEBER and (spec.get('originShipName')!=base['name'] or
                hull['size']!=base['A_Hull']['size'] or any(
                hull['POSITIONS'][m['hardpoint']]!=base['A_Hull']['POSITIONS'][m['hardpoint']]
                for m in battery['main']))):
            raise ValueError('unverified Kleber variant turret geometry')
        # 942 main-slot observations in five co-op games of build 13699633.
        height=11.6415
        source='median own hoop gunPos.y x 30, five cooperative battles'
    else:
        height=round(median(2*hull['size'][2]*hull['POSITIONS'][m['hardpoint']][2]
                            for m in battery['main']),4)
        source='normalized hardpoint height x hull height x 2, estimated'
    for shell in battery['shells'].values():
        other,=[p for p in ref['Projectile'] if p['name']==shell['name']]
        curve=table(shell,height,other,destroyer=True)
        curve['height_source']=source
        yield shell['id'],curve


def knife_evidence(reference_hash, source_hash):
    source=json.loads((ROOT/'experiments/destroyers/catalog.json').read_bytes())
    if (source['build']!=BUILD or source['schema']!=1 or source['source_sha256']!=source_hash
            or source['sector_reference']['sha256']!=reference_hash):
        raise ValueError('knife configuration does not belong to this catalogue')
    return {k:source[k] for k in ('build','schema','source_sha256','effects','waterlines')}


def assemblies(ship,ref):
    """Walk actual module dependencies. A shared AB mount is not A plus B."""
    result={}
    for entry in ship['ShipUpgradeInfo'].values():
        if not isinstance(entry,dict) or entry.get('ucType')!='_Hull':continue
        parts=entry['components']
        h,=parts['hull']
        if h in result:raise ValueError('ambiguous hull assembly')
        def get(name):
            values=parts.get(name) or []
            if not values:return None
            value,=values
            return value
        main=get('artillery')
        second=get('atba')
        tubes=get('torpedoes')
        pos=ref[h]['POSITIONS']
        guns=mounts(ship,ref,main,h)
        result[h]=dict(main=guns,secondary=mounts(ship,ref,second,h),
                       torpedo=mounts(ship,ref,tubes,h) if tubes else [],
                       components=dict(main=main,secondary=second,torpedo=tubes,instruction=get('specials')),
                       health=ship[h]['health'],secondary_m=ship[second]['maxDist'],
                       main_m=ship[main]['maxDist'],
                       mount_height_estimate_m=round(median(2*ship[h]['size'][2]*pos[g['hardpoint']][2]
                                                          for g in guns),4))
    return result


def torpedo_racks(ship, component, mounts, gp):
    """Bind launch geometry to this assembly, independently of projectile identity."""
    racks=[]
    for mount in mounts:
        key,=mount['ammo']
        sign=-1 if mount['position'][1]==2 else 1
        sector=dict(horizSector=mount['sector'],deadZone=mount['dead'])
        active=[angle for angle in range(180) if available(sign*(angle+.5),sector,mount['base'])]
        if not active or len(active)!=max(active)-min(active)+1:
            raise ValueError('discontinuous torpedo sector')
        racks.append(dict(mount,arc=[min(active),max(active)+1],
            angles=plain(ship[component][mount['hardpoint']]['torpedoAngles']),
            projectile=take(gp[key],('name','id','alphaDamage','damage','speed','maxDist','armingTime','uwCritical'))))
    # The shared fan and damage calculation requires uniform tubes within a loadout.
    if any(any(r[k]!=racks[0][k] for k in ('ammo','barrels','angles','reload','rotation')) for r in racks):
        raise ValueError('mixed torpedo battery')
    return racks


def gunboat_battery(parameter,gp,ref):
    """Bind each gun, shell and launcher to the single reviewed hull layout."""
    rs,=[s for s in ref['Ship'] if s['id']==parameter]
    ship=plain(gp[rs['name']])
    if ship['id']!=parameter or rs['level']!=10:raise ValueError('gunboat hull mismatch')
    main_key,=[k for k in ship if k.endswith('_Artillery') and isinstance(ship[k],dict)]
    main=mounts(ship,rs,main_key)
    if not main or len({(tuple(m['ammo']),m['barrels']) for m in main})!=1:
        raise ValueError('unverified gunboat battery')
    shells={gp[k].ammoType:take(gp[k],SHELL) for k in main[0]['ammo']}
    gun=ship[main_key]
    switch=gun.get('SwitchableModeArtilleryModule')
    if switch:
        alt,=switch['secondaryAmmoList']
        if set(shells)!={'CS'} or switch['shotsCount']!=1 or gp[alt].ammoType!='CS':
            raise ValueError('unsupported alternate gun mode')
        shells['CS_ALT']=take(gp[alt],SHELL)
    elif set(shells)!={'AP','HE'}:
        raise ValueError('unexpected fixed ammunition')
    racks=[]
    components=[k for k in ship if k.endswith('_Torpedoes') and isinstance(ship[k],dict)]
    if components:
        name,=components
        racks=torpedo_racks(ship,name,mounts(ship,rs,name),gp)
        # The HUD slot is not the location of the physical launcher.
        # Centreline tubes can serve both sides; both banks of paired
        # wing launchers can be aft of the ship's position origin.
        layout=rs['A_Hull']
        length,beam=layout['size'][:2]
        for rack in racks:
            lateral,longitudinal=layout['POSITIONS'][rack['hardpoint']][:2]
            arcs={}
            for side in (-1,1):
                angles=[a for a in range(180) if available(side*(a+.5),
                    dict(horizSector=rack['sector'],deadZone=rack['dead']),rack['base'])]
                if not angles:continue
                if len(angles)!=max(angles)-min(angles)+1:
                    raise ValueError('split gunboat torpedo arc')
                arcs[str(side)]=[min(angles),max(angles)+1]
            side=0 if lateral==0 else (1 if lateral>0 else -1)
            if set(arcs)!=({'1','-1'} if side==0 else {str(side)}):
                raise ValueError('torpedo rack location disagrees with physical arcs')
            interval=ship[name][rack['hardpoint']]['timeBetweenShots']
            if not 0<interval<2:raise ValueError('unbound launcher cadence')
            rack.update(side=side,arcs=arcs,interval_s=interval,deck_offset_m=[round(lateral*beam,5),
                                                           round(longitudinal*length,5)])
    initial=shells.get('HE') or shells['CS']
    return dict(parameter_id=parameter,name=rs['name'],main=main,main_range_m=gun['maxDist'],
        shells=shells,secondary=dict(schema=1,parameterId=parameter,build=BUILD,
            mounts=[],fullSideReference=0),torpedo=racks,instruction=None,
        torpedo_range_km=racks[0]['projectile']['maxDist']*.03 if racks else None,
        shell_table=str(initial['id'])+'.json')


def gunboat_curves(record,ref):
    """The two SAP IDs share physics, but retain their own verified file identities."""
    spec,=[x for x in ref['Ship']if x['id']==record['parameter_id']]
    hull=spec['A_Hull']
    height=round(median(2*hull['size'][2]*hull['POSITIONS'][m['hardpoint']][2]
                        for m in record['main']),4)
    for ammo in record['shells'].values():
        other,=[x for x in ref['Projectile'] if x['name']==ammo['name']]
        # Preserve the existing archive curves that also belong to the
        # original development catalogue, including their verified limits.
        legacy=json.loads((ROOT/'experiments/destroyers/catalog.json').read_bytes())['ships']
        if str(record['parameter_id']) in legacy:
            source='normalized hardpoint height x hull height x 2, estimated'
        else:
            source='normalized hardpoint position x hull height x 2, estimated'
            times=other['TRAJECTORY']['flightTime']
            stop=next((i for i,t in enumerate(times) if i and (not t or t>16.)),len(times))
            other=dict(other,TRAJECTORY=dict(other['TRAJECTORY'],flightTime=times[:stop]))
        arc=table(ammo,height,other,destroyer=True)
        arc['height_source']=source
        yield ammo['id'],arc


def compile_weapons(path):
    resources=ROOT/'assets/parameters'/BUILD
    raw=(resources/'GameParams.pickle').read_bytes()
    gp=decode_parameters(raw)
    reference=path.read_bytes();ref=json.loads(reference)
    if not ref['VERSION'].endswith('15.11'):raise ValueError('client versions differ')
    ships={};curves={}
    for parameter in PORT_SHIPS:
        if parameter in GUNBOATS:
            ships[str(parameter)]=gunboat_battery(parameter,gp,ref)
            for key,curve in gunboat_curves(ships[str(parameter)],ref):
                if key in curves and curve!=curves[key]:
                    raise ValueError('inconsistent gunboat trajectory for a shared shell')
                curves[key]=curve
            continue
        if parameter in KNIFE_SHIPS:
            ships[str(parameter)]=knife_battery(parameter,gp,hashlib.sha256(reference).hexdigest(),
                                                hashlib.sha256(raw).hexdigest())
            for key,curve in knife_curves(ships[str(parameter)],ref):
                if key in curves and curve!=curves[key]:
                    raise ValueError('inconsistent destroyer trajectory for a shared shell')
                curves[key]=curve
            continue
        rs,=[s for s in ref['Ship'] if s['id']==parameter]
        ship=plain(gp[rs['name']])
        if ship['id']!=parameter:raise ValueError('reference hull mismatch')
        variants={}
        tube_component='A_Torpedoes'
        special='A_Specials'
        if parameter in MODULE_FLEET:
            variants=assemblies(ship,rs)
            base=variants['A_Hull']
            main,aux,tubes=base['main'],base['secondary'],base['torpedo']
            tube_component=base['components']['torpedo']
            special=base['components']['instruction']
            # The role advertises a fixed launcher count. Per-hull tubes,
            # firing arcs, fan and reload are bound separately below.
            for hull,layout in variants.items():
                if (layout['main']!=main or len(layout['torpedo'])!=len(tubes) or
                        layout['mount_height_estimate_m']!=base['mount_height_estimate_m'] or
                        layout['components']['instruction']!=special):
                    raise ValueError('unreviewed upgraded weapon assembly '+rs['name']+' '+hull)
        else:
            main=mounts(ship,rs,'A_Artillery')
            aux=mounts(ship,rs,'A_ATBA')
            tubes=mounts(ship,rs,tube_component)
        if any(m['ammo']!=main[0]['ammo'] for m in main):raise ValueError('mixed battery')
        shells={gp[key].ammoType:take(gp[key],SHELL)for key in main[0]['ammo']}
        ap=shells['AP']
        tubes=torpedo_racks(ship,tube_component,tubes,gp)
        for shell in shells.values():
            if shell['id']==4171219760:continue
            height=variants['A_Hull']['mount_height_estimate_m'] if variants else HEIGHT.get(parameter,18.838500380516052)
            original=curves.get(shell['id'])
            if original and original['gun_height_m']==height:continue
            other,=[p for p in ref['Projectile'] if p['name']==shell['name']]
            curve=table(shell,height,other)
            if variants:
                curve['height_source']='normalized hardpoint position × hull height × 2, estimated; not a live muzzle measurement'
            if original:
                # A common shell can be fired at different heights. Keep the
                # legacy ammo file and choose the correct trajectory at load.
                original.setdefault('by_ship',{})[str(parameter)]=curve
            else:
                curves[shell['id']]=curve
        instruction=(ship.get(special) or {}).get('RageMode')
        if bool(instruction)!=(parameter in (LIBERTAD,LATOUCHE_TREVILLE,*PAN_AMERICAN_BATTLESHIPS)):
            raise ValueError('combat instruction availability changed')
        if instruction:
            instruction={k:instruction[k] for k in ('rageModeName','isAutoUsage','boostDuration','modifiers')}
            if instruction['isAutoUsage'] or instruction['boostDuration']<=0:
                raise ValueError('review manual instruction')
        ships[str(parameter)]=dict(parameter_id=parameter,name=rs['name'],main=main,instruction=instruction,
            secondary=secondary(aux,rs,gp),torpedo=tubes,shells=shells,
            shell_table=('main-ap-arcs' if ap['id']==4171219760 else str(ap['id']))+'.json')
        if variants:
            record=ships[str(parameter)]
            record['hulls']={}
            for key,layout in variants.items():
                block={k:v for k,v in layout.items() if k not in ('secondary','main','torpedo')}
                if layout['secondary']!=aux:
                    block['secondary']=secondary(layout['secondary'],rs,gp)
                racks=torpedo_racks(ship,layout['components']['torpedo'],layout['torpedo'],gp)
                if racks!=tubes:
                    block['torpedo']=racks
                record['hulls'][key]=block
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
