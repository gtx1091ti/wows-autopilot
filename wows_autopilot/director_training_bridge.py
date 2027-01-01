"""Passive whole-battle provider backed by the actual BattleDirector.

This is an observation adapter, not authority to control a client. In particular,
the inherited turret/yaw correspondence and reload estimates remain unverified.
A separate, bounded training scope must validate any eventual input request.
"""
from .client_data import profile as client_profile
import copy
import json
import math
import queue
import shutil
import subprocess
import threading
from pathlib import Path

from .foundation_replay_bridge import FoundationReplayBridge, FoundationWorker
from .torpedo_tracking import TorpedoTracker
from .carrier_search import CarrierSearch
from .world_state import component_rows
from .observation_expiry import ObservationExpired
from .weapon_ui import decode_main_ui
from .control_rollout import MotionParameters


def fresh_salvo_evidence(previous,current):
    """Invalidate cached orders on an actual firing or loss of evidence."""
    if current.get('shells') or (previous or {}).get('shells'):
        return True
    def aim(r):
        return [(a['id'],a['parameterId'],a['bearing'],a['distance']) for a in (r or {}).get('aimHints',())]
    if aim(previous)!=aim(current) or current.get('turretHints') or (previous or {}).get('turretHints'):
        return True
    def guns(r):
        return {(scope,s['id'],s['parameterId'],g['index']):g['age']
                for scope in ('sources','unseenBatteries')
                for s in (r or {}).get(scope,()) for g in s['fired']}
    earlier=guns(previous)
    newer=guns(current)
    return earlier.keys()!=newer.keys() or any(age+.1<earlier[key] for key,age in newer.items())



def checked_public_map(value):
    """Accept explicit map geometry only; never synthesize an obstacle-free map."""
    if not isinstance(value, dict):
        raise ValueError('explicit public map required')
    for key in ('mapName', 'calibrationId', 'source'):
        if not isinstance(value.get(key), str) or not value[key]:
            raise ValueError('public map '+key+' required')
    if value.get('frame') != 'centered_east_north_km':
        raise ValueError('centered metric public map required')
    for key in ('widthKm', 'heightKm'):
        number = value.get(key)
        if type(number) not in (int, float) or not math.isfinite(number) or not 1 <= number <= 200:
            raise ValueError('valid public map '+key+' required')
    result = {key: value[key] for key in ('mapName', 'calibrationId', 'source', 'frame', 'widthKm', 'heightKm')}
    for key, limit in (('obstacles', 128), ('searchWaypoints', 64)):
        rows = value.get(key)
        if not isinstance(rows, list) or len(rows) > limit or (key == 'searchWaypoints' and not rows):
            raise ValueError('explicit bounded public map '+key+' required')
        result[key] = []
        for row in rows:
            coordinates = ('x', 'n', 'radiusKm') if key == 'obstacles' else ('x', 'n')
            if not isinstance(row, dict) or any(type(row.get(k)) not in (int, float) or not math.isfinite(row[k]) for k in coordinates):
                raise ValueError('finite public map geometry required')
            if abs(row['x']) >= value['widthKm']/2 or abs(row['n']) >= value['heightKm']/2:
                raise ValueError('public map point outside dimensions')
            if key == 'obstacles' and not 0 < row['radiusKm'] <= max(value['widthKm'], value['heightKm']):
                raise ValueError('positive bounded obstacle radius required')
            result[key].append({k: row[k] for k in coordinates})
    return result


def planning_battery_sample(packet):
    """Exact input to the tactical rollout, in solver mount order, for replay only.

    The UI bar can follow another mount during a split salvo. A selected
    target also need not have acquired the gun lock. Do not infer either
    from the proposal or from a later action.
    """
    bank=packet.get('bank')
    if not isinstance(bank,list) or not bank or type(packet.get('sequence')) is not int:
        return None
    mounts=[]
    for row in bank:
        if not isinstance(row,dict) or type(row.get('available')) is not bool:
            return None
        values=[row.get(k) for k in ('yaw','readyAt','reloadSeconds')]
        if not all(type(v) in (int,float) and math.isfinite(v) for v in values) or values[2]<=0:
            return None
        mounts.append([*values,row['available']])
    observed=packet.get('trainedBattery')
    lock=None
    if (isinstance(observed,dict) and observed.get('sourceSequence')==packet['sequence']
            and isinstance(observed.get('target'),str)
            and isinstance(observed.get('alignedMounts'),list)
            and any(type(k) is int and 0<=k<len(bank)*256 and k%256==0
                    for k in observed['alignedMounts'])):
        lock=observed['target']
    return {'source':packet['sequence'],'trained':lock,'mounts':mounts}


class DirectorWorker(FoundationWorker):
    """JSON-lines worker, reusing the existing bounded response/cleanup methods."""
    response_timeout=3.
    def __init__(self, root, public_map, motion_bundle=None,*,offline_field=False):
        self.root = Path(root)
        self.motion_bundle=copy.deepcopy(motion_bundle)
        self.public_map = checked_public_map(public_map)
        self.line_layout = None
        self.carrier_search = None
        self.execution_feedback = None
        self.trained_target = None
        self.secondary_hit_at = None
        self.observed_torpedoes = []
        self.unresolved_torpedoes = 0
        node = shutil.which('node')
        if not node:
            raise RuntimeError('Node runtime unavailable')
        command=[node,str(self.root/'tools/director_training_worker.cjs')]
        if offline_field:command.append('--offline-terrain-field')
        if motion_bundle is not None:command.append('--require-shared-motion')
        self.process = subprocess.Popen(command,
            cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.replies = queue.Queue()
        def read():
            for line in self.process.stdout:
                self.replies.put(line)
            self.replies.put(None)
        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()

    def request(self, packet):
        packet = copy.deepcopy(packet)
        if hasattr(self,'terrain_packet'):packet['navigationTerrain']=self.terrain_packet
        if getattr(self,'offline_goal',None):packet['offlineTransitGoal']=self.offline_goal
        if getattr(self,'terminal_destination',None) is not None:
            packet['terminalDestination']=dict(self.terminal_destination)
            packet['terminalExecutionVeto']=getattr(self,'terminal_veto',False)
        if self.motion_bundle is not None:packet['sharedMotion']=copy.deepcopy(self.motion_bundle)
        if getattr(self,'steering_context',None) is not None:
            packet['steeringSafetyContext']=self.steering_context
        packet['lineLayout'] = self.line_layout
        if self.carrier_search:
            packet['carrierSearch'] = self.carrier_search
        packet['executionFeedback'] = {'mainShot':self.execution_feedback,'secondaryHitAt':self.secondary_hit_at,
                                       'basePressure':getattr(self,'base_pressure',None),
                                       'searchAreas':getattr(self,'search_areas',None)}
        packet['navigationVerdict'] = getattr(self,'navigation_verdict',None)
        packet['trainedBattery']=self.trained_target
        packet['publicMap'] = copy.deepcopy(self.public_map)
        packet['map']['calibrationId'] = self.public_map['calibrationId']
        if getattr(self,'salvo_observation',None) is not None:
            packet['salvoObservation']=self.salvo_observation
        if getattr(self,'encounter_offer',None) is not None:
            packet['encounterOffer']=self.encounter_offer
        packet['observedTorpedoes'] = copy.deepcopy(self.observed_torpedoes)
        packet['unresolvedTorpedoCount'] = self.unresolved_torpedoes
        packet['unresolvedTorpedoPositions'] = copy.deepcopy(getattr(self, 'unresolved_positions', []))
        packet['ownTorpedoes'] = copy.deepcopy(getattr(self, 'own_torpedoes', []))
        proposal=super().request(packet)
        binding=getattr(self,'binding',None)
        if binding is None or proposal.get('status')!='planning_proposal':return proposal
        sequence=packet['sequence']
        if not binding.match_worker(proposal['strategy'].get('terrainModel'),sequence):
            binding.reject('worker and execution field bindings differ')
            raise ValueError('worker and execution field bindings differ')
        incoming=(proposal['strategy'].get('navigationGuard') or {}).get('inheritedShoreEdges')
        occupied=binding.occupied
        if (incoming is None)!=(occupied is None) or (occupied and set(incoming or [])!=occupied.initial):
            binding.reject('local shoreline identity differs')
            raise ValueError('local shoreline identity differs')
        if proposal.get('sourceSequence')==sequence and isinstance(proposal.get('diagnostics'),dict):
            sample=planning_battery_sample(packet)
            if sample is not None:
                proposal['diagnostics']['planningBattery']=sample
        return proposal


class DirectorTrainingBridge(FoundationReplayBridge):
    offline_only = True

    def observe_live_salvos(self,path):
        """Attach the optional plain stream only on a formal battle host."""
        from .salvo_observation import SalvoObserver
        self.salvo_observer=SalvoObserver(path,self.catalog)
        if getattr(self,'fire_watch',None) is not None:
            self.fire_watch.close()
        self.fire_watch=self.fire_watch_error=None
        try:
            from .fire_watch import FireWatch
            self.fire_watch=FireWatch(self.root,self.catalog)
        except (ImportError,RuntimeError,OSError) as exc:
            self.fire_watch_error=type(exc).__name__
        self.cached=None

    def close(self):
        try:
            super().close()
        finally:
            if getattr(self,'fire_watch',None) is not None:
                self.fire_watch.close()

    def __init__(self, root, public_map, interval=1.5, *, use_live_weapon_ranges=False,motion_bundle=None,offline_terrain_report=None):
        public_map = checked_public_map(public_map)
        if type(interval) not in (int, float) or not 0 < interval <= 1.5:
            raise ValueError('proposal refresh interval must be at most 1.5 seconds')
        self.motion_bundle=copy.deepcopy(motion_bundle)
        self.guard_parameters=MotionParameters(**motion_bundle['parameters']) if motion_bundle else None
        self.field_report=offline_terrain_report
        if offline_terrain_report is not None:
            from .terrain_field import TerrainBinding
            self.field_binding=TerrainBinding();self.field_descriptor=None
            self.field_manifest=json.loads((client_profile.data_root(root)/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
        self.public_map = public_map
        self.torpedoes = TorpedoTracker()
        self.carrier_search = CarrierSearch()
        self.own_torpedoes = TorpedoTracker(own=True)
        self.ui_schema=json.loads((Path(root)/'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf8'))
        def start(directory):
            if offline_terrain_report is not None:
                return DirectorWorker(directory,public_map,motion_bundle,offline_field=True)
            if motion_bundle is not None:
                return DirectorWorker(directory,public_map,motion_bundle)
            return DirectorWorker(directory,public_map)
        super().__init__(root, interval, use_live_weapon_ranges=use_live_weapon_ranges, _worker_factory=start)
        self.terminal_destination=None
        self._terminal_veto=False

    def set_terminal_destination(self,point):
        if point is not None:
            if (not isinstance(point,dict) or set(point)!={'x','n','arrival'} or point['arrival']!='stop'
                    or any(type(point[k]) not in (int,float) or not math.isfinite(point[k])
                           or abs(point[k])>=self.public_map[dimension]/2 for k,dimension in (('x','widthKm'),('n','heightKm')))):
                raise ValueError('explicit metric stop destination required')
            point=dict(point)
        if point!=self.terminal_destination:
            self.cached=None
            self.terminal_destination=point

    def cancel_terminal_for_execution(self):
        if self.terminal_destination is not None:
            self._terminal_veto=True
            self.cached=None

    def observe_execution(self,feedback):
        self.worker.execution_feedback=feedback

    def observe_navigation(self,verdict):
        """WP7: the execution guard's verdict on the latest proposal, returned to the director next request."""
        self.worker.navigation_verdict=dict(verdict) if verdict else None

    def observe(self, world, frame, motion, current, assessment, objective, legacy_focus):
        # A late sample must not change the active terrain, contacts, clocks,
        # or worker. This check precedes every stateful operation (Rio 411-412).
        if not 0 <= world.age_seconds <= .75:
            raise ObservationExpired('fresh whole-battle observation required')
        if getattr(self,'fleet_models',None) is not None:
            model,bundle=self.fleet_models.for_world(world)
            if (self.motion_bundle or {}).get('identity')!=bundle['identity']:
                self.cached=None
            self.motion_bundle=self.worker.motion_bundle=bundle
            self.guard_parameters=model.parameters
        if world.map_name != self.public_map['mapName']:
            raise ValueError('observed map name differs from public map')
        for observed, supplied in ((world.map_width_km, self.public_map['widthKm']),
                                   (world.map_height_km, self.public_map['heightKm'])):
            if observed is None or not math.isclose(observed, supplied, rel_tol=0, abs_tol=1e-6):
                raise ValueError('observed map dimensions differ from public map')
        if getattr(self,'field_report',None) is not None:
            from .terrain_field import export_worker_field
            binding=self.field_binding
            self.worker.binding=binding
            source=binding.observe(self.root,world,frame,self.field_report,self.public_map,self.field_manifest)
            self.cached=None
            if source!='field':
                raise ValueError('verified navigation field unavailable: '+str(binding.reason))
            if self.field_descriptor is None:
                try:self.field_descriptor=export_worker_field(self.root/'output/map-distance-fields/packed',binding)
                except (OSError,ValueError) as exc:
                    binding.reject(exc)
                    raise
            self.worker.terrain_packet=dict(self.field_descriptor,source='field')
            pose=(motion.x-world.map_width_km/2,motion.north-world.map_height_km/2,motion.heading_deg)
            confirmed=getattr(self,'shore_contact_observation',None)==(world.source_session,world.battle_serial,world.sequence)
            binding.contact(pose,world.game_clock,obstructed=motion.obstructed,confirmed=confirmed)
        self.worker.terminal_destination=getattr(self,'terminal_destination',None)
        self.worker.terminal_veto=getattr(self,'_terminal_veto',False)
        if self.worker.terminal_destination is not None:
            self.cached=None
        # ModsAPI.constants.RIBBON_SECONDARY_CALIBER. A hit is evidence of
        # useful output even when no main turret can bear on this posture.
        self.worker.secondary_hit_at=max((r['game_clock'] for r in (frame.get('ribbon_capture') or {}).get('events',[])
            if r.get('ribbon_id')==13 and type(r.get('game_clock')) in (int,float) and r['game_clock']<=world.game_clock),default=None)
        info=component_rows(frame,'battleInfo')
        self.worker.base_pressure=None
        self.worker.search_areas=None
        coop=(len(info)==1 and info[0].get('battleType')=='CooperativeBattle'
              and info[0].get('battleTypeGameParamsId')==0 and info[0].get('isReplayPlaying') is False)
        if len(info)==1 and (info[0].get('scenario')=='asymm_2point_coop' or coop or
                            info[0].get('battleTypeGameParamsId') in (4273843120,4266503088)):
            from .capture_zones import capture_zones
            zones=capture_zones(frame,world)
            locations=[dict(x=(z['x']-.5)*world.map_width_km,n=(.5-z['y'])*world.map_height_km,
                            enemy=z['invader']=='enemy',contested=z['contested']) for z in zones
                       if 0<=z['x']<=1 and 0<=z['y']<=1]
            if len(zones)==len(locations)==2 and (info[0].get('scenario')=='asymm_2point_coop' or coop):
                self.worker.base_pressure=locations
            if len(zones)==len(locations)==3:
                # Occupation and an active capture carry different evidence.
                # Preserve the stable zone geometry, never attach a ship id.
                self.worker.search_areas=[dict(p,owner=z.get('owner'),radius=z.get('radius_km'))
                                          for p,z in zip(locations,zones)]
        if self.worker.line_layout is None and len(info)==1 and (coop or info[0].get('battleTypeGameParamsId') in (4273843120,4266503088)):
            own=next(s for s in world.ships if s.own)
            team=[s.map_xy for s in world.ships if s.team_id==own.team_id and s.map_xy is not None]
            if own.map_xy is not None and team:
                def point(x,y):return {'x':(x-.5)*world.map_width_km,'n':(.5-y)*world.map_height_km}
                zones=[]
                for row in component_rows(frame,'capturePoint'):
                    loc=(row.get('map_position') or {}).get('position') or {}
                    if row.get('active') and all(type(loc.get(k)) in (int,float) and 0<=loc[k]<=1 for k in ('x','y')):
                        zones.append(dict(point(loc['x'],loc['y']),label=str(row.get('label') or row.get('id'))))
                enemy_ids=[str(r['ui_id']) for r in frame.get('roster_parameters',[]) if
                    type(r.get('ui_id')) is int and type(r.get('team_id')) is int and r['team_id']!=own.team_id]
                self.worker.line_layout={'spawn':point(*own.map_xy),'objectives':zones,'enemyRoster':enemy_ids,
                    'teamOrigin':point(sum(x for x,y in team)/len(team),sum(y for x,y in team)/len(team))}
        hint = self.carrier_search.observe(world, frame, self.catalog)
        if hint != self.worker.carrier_search:
            self.cached = None
            self.worker.carrier_search = hint
        tracks = self.torpedoes.update(world, frame, world.map_width_km, world.map_height_km)
        cached_order=(self.cached or {}).get('execution',{}).get('platformSafety') or {}
        if cached_order.get('state') in ('buffer_degraded','collision_predicted','no_validated_substitute') and cached_order.get('sourceSequence')!=world.sequence:
            self.cached=None
        if self.guard_parameters is not None and frame.get('schema')==2:
            from .navigation_validation import steering_context
            self.worker.steering_context=steering_context(world,frame,motion,self.guard_parameters,
                self.public_map,tracks,world.game_clock+world.age_seconds)
        if getattr(self.worker,'steering_context',None) is not None:
            self.worker.steering_context['pending_navigation']=getattr(self,'navigation_pending',None)
            self.worker.steering_context['pending_axes']=getattr(self,'navigation_pending_axes',[])
            self.worker.steering_context['independent_helm']=bool(getattr(self,'independent_helm',False))
        observed_torpedoes, unresolved_positions = [], []
        for track in tracks:
            position = {'x': track['x']-world.map_width_km/2, 'n': track['north']-world.map_height_km/2,
                        'uncertaintyKm': track['uncertainty_km']}
            if not track['velocity_known']:
                unresolved_positions.append(position)
                continue
            observed_torpedoes.append({**position,
                'h': math.degrees(math.atan2(track['vx'], track['vn'])) % 360,
                'speed': math.hypot(track['vx'], track['vn'])/.0026854})
        self.worker.observed_torpedoes = observed_torpedoes
        self.worker.unresolved_positions = unresolved_positions
        if getattr(self,'salvo_observer',None) is not None:
            evidence=self.salvo_observer.observe(world,frame)
            watch=getattr(self,'fire_watch',None)
            if watch is not None:
                try:
                    watch.submit(world,evidence,self.salvo_observer.delivery)
                    self.fire_watch_error=None
                except Exception as exc:
                    # An optional downstream recorder has no ownership of
                    # either cached decisions or the execution lease.
                    self.fire_watch_error=type(exc).__name__
            if fresh_salvo_evidence(getattr(self.worker,'salvo_observation',None),evidence):
                self.cached=None
            self.worker.salvo_observation=evidence
        # Our own running torpedoes: a second salvo at a target waits until none can still hit it.
        self.worker.own_torpedoes = [{'x': t['x']-world.map_width_km/2, 'n': t['north']-world.map_height_km/2,
            'vx': t['vx'], 'vn': t['vn'], 'id': t['id']}
            for t in self.own_torpedoes.update(world, frame, world.map_width_km, world.map_height_km)]
        ui=decode_main_ui(frame,self.ui_schema)
        lock=ui.get('main_lock_candidate_ids') or []
        battery=None
        if ui.get('state')=='decoded_ui_observation' and len(lock)==1 and not ui.get('missing'):
            aligned=[g['ui_gun_id'] for g in ui['guns'] if g.get('aim_ready_from_ui') is True
                     and g.get('state_name') in ('READY','RELOAD')]
            if aligned:
                battery={'target':str(lock[0]),'sourceSequence':world.sequence,'alignedMounts':aligned}
        previous=getattr(self.worker,'trained_target',None)
        if (previous or {}).get('target')!=(battery or {}).get('target'):self.cached=None
        self.worker.trained_target=battery
        self.worker.unresolved_torpedoes = len(tracks)-len(observed_torpedoes)
        # Re-evaluate the disappearance edge too. A real wave remains
        # owned by TorpedoEvasion until the swept passage is complete.
        cached_strategy = (self.cached or {}).get('strategy') or {}
        if tracks or cached_strategy.get('torpedoCourse') or cached_strategy.get('torpedoEvasion'):
            self.cached = None
        encounters=getattr(self,'close_encounters',None)
        if encounters is not None:
            self.worker.encounter_offer=encounters.observe(self.field_binding,world,frame,motion)
        try:
            result = super().observe(world, frame, motion, current, assessment, objective, legacy_focus)
            self._terminal_veto=False
        except TimeoutError:
            previous=self.worker
            if getattr(self,'field_report',None) is not None:
                # Worker lifetime is independent of the verified field. Re-export
                # and verify it on the next fresh observation before any new order.
                self.field_descriptor=None
                self.worker=DirectorWorker(self.root,self.public_map,self.motion_bundle,offline_field=True)
            else:self.worker=DirectorWorker(self.root,self.public_map,self.motion_bundle) if self.motion_bundle is not None else DirectorWorker(self.root,self.public_map)
            self.worker.line_layout=previous.line_layout
            self.worker.execution_feedback=previous.execution_feedback
            self.worker.secondary_hit_at=previous.secondary_hit_at
            self.cached=None
            raise
        result['mode'] = 'offline_battle_director'
        result['public_map'] = copy.deepcopy(self.public_map)
        result['director_used'] = True
        result['observed_torpedo_tracks'] = len(tracks)
        # Return detached data: consumer annotations cannot alter the cached
        # proposal's source sequence, target, or original lease.
        detached=copy.deepcopy(result)
        if encounters is not None and encounters.order:
            proposal=detached.get('proposal') or {}
            strategy=proposal.get('strategy') or {}
            confirmed=strategy.get('closeEncounter')
            expected=encounters.order
            if (confirmed and confirmed.get('target')==expected['target'] and
                    confirmed.get('side')==expected['side'] and proposal.get('sourceSequence')==world.sequence and
                    str(detached.get('focus_id'))==expected['target']):
                from .knife_gunnery import WIDE_OBSERVATION
                window=dict(expected['torpedoWindow'])
                eta=confirmed['window']['at']
                window['releaseIn']=min(window['releaseIn'],eta)
                window['wideAt']=min(window['wideAt'],world.game_clock+eta-window['trainSeconds']-WIDE_OBSERVATION)
                strategy['closeEncounter']={**expected,**confirmed,'torpedoWindow':window}
        return detached
