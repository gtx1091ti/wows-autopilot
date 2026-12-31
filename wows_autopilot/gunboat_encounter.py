"""An unexpected close contact may borrow the common torpedo sight.

The open-water director still owns movement, terrain and fleet risk. No
approach, ram, depth-charge or permanent target priority is inherited.
"""
from dataclasses import replace
from math import degrees, isfinite

from .fleet_loadout import fire_profile
from .fleet_weapons import battery
from .knife_fire import MAX_DISTANCE, _window
from .knife_geometry import KNOT, XY, centre, difference, nominal_ray
from .knife_gunnery import torpedo_window
from .knife_navigation import Water
from .knife_observation import Hardware, Kit, ContactHistory, visible_contacts, full_racks
from .knife_policy import Salvos, aiming_bank
from .ship_identity import GUNBOATS

ENCOUNTER_KM=4.


def gunboat_kit(parameter,armament):
    """Only the bound physical mount configuration can enter a close pass."""
    if parameter not in GUNBOATS or not battery(parameter)['torpedo']:
        raise ValueError('no open water torpedo battery')
    records=battery(parameter)['torpedo']
    projectile=records[0]['projectile']
    if (not armament or armament.get('id')!=projectile['id'] or
            not all(type(armament.get(k)) in (float,int) and isfinite(armament[k]) and armament[k]>0
                    for k in ('speed','rangeKm','rotationScale','damage'))):
        raise ValueError('missing fitted torpedo evidence')
    mounts=[]
    for index,m in enumerate(records):
        side=m['side']
        if (m['projectile']!=projectile or m['barrels']!=records[0]['barrels'] or
            m['barrels'] not in (3,5) or not 0<m['interval_s']<2 or
            set(m['arcs'])!=({'1','-1'} if not side else {str(side)}) or
            any(a!=m['arc'] for a in m['arcs'].values())):
            raise ValueError('unbound rack geometry')
        x,y=m['deck_offset_m']
        mounts.append(Hardware(m['hardpoint'],side,index,tuple(m['position']),
            XY(x/1000.,y/1000.),tuple(m['arc']),m['rotation']*armament['rotationScale'],
            tuple(m['angles']),m['interval_s'],m['barrels']))
    if len({m.hud for m in mounts})!=len(mounts):raise ValueError('ambiguous launcher display')
    return Kit(parameter,projectile['id'],tuple(mounts),armament['speed']*KNOT,armament['rangeKm'],
               projectile['armingTime'],round(armament['damage']),projectile['alphaDamage'],projectile['damage'])


class CloseEncounters:
    """A first sighting inside four km is not a license to chase another ship."""
    def __init__(self,family):
        self.fleet_models=family
        self.root=family.root
        self.parameter=family.base.ship_id
        hardware=battery(self.parameter)['torpedo']
        if self.parameter not in GUNBOATS or not hardware:
            raise ValueError('close encounter requires an equipped open-water hull')
        self.kit=None
        self.salvos=Salvos(((m['hardpoint'],m['side']) for m in hardware),ram_after_spent=False)
        self.field_binding=self.water=None
        self.context=None
        self.reset()

    def reset(self):
        self.seen=set()
        self.eligible=set()
        self.history=ContactHistory(navigation=True)
        self.order=None
        self.salvos.interrupt()

    def observe(self,binding,world,frame,motion):
        self.order=None
        own=next(s for s in world.ships if s.own)
        identity=(world.source_session,world.battle_serial,world.own_id)
        if (own.parameter_id!=self.parameter or own.entity_id!=world.own_id or
                self.context not in (identity,None)):
            raise ValueError('changed close encounter identity')
        self.context=identity
        self.field_binding=binding
        if binding is None or binding.source!='field':
            self.water=None
            return None
        if self.water is None or self.water.field is not binding.field:
            self.water=Water(binding.field)
        now=world.game_clock
        rows={s.entity_id:s for s in world.ships if s.alive and not s.own and
              s.team_id is not None and s.team_id!=own.team_id and s.kind in
              ('Destroyer','Cruiser','Battleship','AirCarrier') and s.map_xy is not None}
        present={(t.entity_id,t.parameter_id) for t in rows.values()}
        # A continuous approach from outside cannot manufacture an encounter.
        within={(t.entity_id,t.parameter_id) for t in rows.values() if
                type(t.distance_km) in (int,float) and 0<t.distance_km<=ENCOUNTER_KM and
                (XY(t.map_xy[0]*world.map_width_km,(1-t.map_xy[1])*world.map_height_km)-centre(motion)).norm()<=ENCOUNTER_KM}
        self.eligible=(self.eligible|(within-self.seen))&within
        self.seen=present
        if not self.eligible and not self.salvos.snapshot().pending:
            self.history.update(now,())
            return None
        try:
            nominal=(fire_profile(self.fleet_models.proof,frame) or {}).get('torpedo')
            kit=gunboat_kit(self.parameter,nominal)
            heading,racks=full_racks(frame,kit,own)
        except (ValueError,KeyError,TypeError,IndexError):
            return None
        self.kit=kit
        motion=replace(motion,heading_deg=heading)
        self.salvos.observe(now,racks)
        contacts=self.history.update(now,visible_contacts(world,own))
        self.salvos.reconcile(now,contacts)
        state=self.salvos.snapshot()
        if state.pending:return None
        if not state.ready:
            self.eligible.clear()
            return None
        physics=self.fleet_models.for_world(world)[0].parameters
        slew=degrees(KNOT*max(physics.propulsion.max_forward*.3,abs(motion.speed_knots))/
                     physics.turning_radius_km)
        offers=[]
        for target in contacts:
            if ((target.id,target.parameter) not in self.eligible or target.hp==0 or
                    state.covered(target,now) or not target.tracked):continue
            ray,_=nominal_ray(target,centre(motion),kit,self.water)
            if not ray:continue
            bearing,seconds=ray
            relative=difference(bearing,motion.heading_deg)
            for side in (-1,1):
                ready=[r for r in aiming_bank(racks,side) if r.side==side and r.ready and r.key in state.ready]
                if not ready:continue
                lo=max(r.sector[0] for r in ready)+2.
                hi=min(r.sector[1] for r in ready)-2.
                if lo>=hi:continue
                # Compare both attainable sides; a centreline launcher
                # participates in each alternative, never in both ledgers.
                wanted=min(hi,max(lo,side*relative))
                turn=abs(difference(relative,side*wanted))
                train=max(abs(difference(bearing,r.yaw))/r.dps for r in ready)
                handoff=torpedo_window(frame,motion,target,side,ready,kit,self.water,now)
                if not handoff:continue
                window=_window(kit,ready,motion,target,[0.]*len(ready),bearing) if turn<=6. else None
                full=bool(window and window.rank[2]==ready[0].barrels)
                # Reward a present pass, not the theoretical maximum
                # damage of a broadside requiring an entire turn around.
                closing=(centre(motion)-target.pos).norm()
                loss=max(0.,closing-MAX_DISTANCE)
                approach=loss/max(.01,kit.speed)
                score=seconds+max(turn/max(.1,slew),train)+approach-2*full-.15*len(ready)
                offers.append((score,dict(id=str(target.id),parameter=target.parameter,side=side,
                    indices=[w.index for w in kit.weapons if any(w.key==r.key for r in ready)],
                    aim=bearing,near=lo,far=hi,full=full,range=closing,train=train,
                    speed=kit.speed,arm=kit.arm,reach=kit.reach,release=MAX_DISTANCE),handoff))
        if not offers:return None
        _,offer,handoff=min(offers,key=lambda v:v[0])
        self.order=dict(phase='pass',reason='close_encounter',side=offer['side'],guard='advance',
            generation=state.generation,mainTarget=int(offer['id']),closingPass=True,
            angularOpportunity=True,fullPattern=offer['full'],torpedoWindow=handoff,
            target=offer['id'],parameter=offer['parameter'],observedAt=now,rangeKm=offer['range'])
        return offer
