"""Historical telemetry -> passive foundation proposals; never a game input path.

Every physical pose and mount sample comes from the recorded frame. Previous
proposals persist as *offline intent*, not as a claim that their controls ran.
"""
from .client_data import profile as client_profile
import json,math,queue,shutil,subprocess,threading
from collections import deque
from pathlib import Path
from .world_state import component_rows
from .surface_course import SurfaceCourse
from .torpedo_hud import torpedo_ui_snapshot
from .combat_instruction import observe_meter
from .surface_ship_facts import load_surface_catalog,surface_weapon_summary


def signed(angle):return (angle+180)%360-180


def mount_reload(gun,index,clock,nominal,previous=None):
    """Separate ready-now status from the period used after the next shot."""
    state=gun.get('state')
    timer=gun.get('reload_progress') or {}
    p=timer.get('progress') or {}
    high,value=p.get('max'),p.get('value')
    # READY publishes a normalized full bar (1/1), including on batteries
    # with a 30+ second cycle. Only an actual RELOAD can measure duration.
    measured=(state==3 and timer.get('binding')=='same_main_gun_ui_entity'
              and timer.get('gun_id')==index<<8 and timer.get('state')=='candidate_observation'
              and p.get('min')==0 and type(high) in (int,float) and type(value) in (int,float)
              and 1<high<=120 and 0<=value<=high)
    old=previous or {}
    if measured:
        return dict(state=state,ready=clock+max(.01,high-value),duration=high,measured_at=clock)
    # Keep a fresh measurement for this mount only. An unavailable mount,
    # a clock discontinuity or an old reading falls back to the bound ship.
    when=old.get('measured_at')
    if state not in (1,3) or when is None or not 0<=clock-when<=old['duration']:
        delay,when=nominal,None
    else:
        delay=old['duration']
    ready=clock if state==1 else clock+delay
    if state==3 and old.get('state')==3 and (when is not None or old.get('measured_at') is None):
        ready=max(clock+.5,old['ready'])
    return dict(state=state,ready=ready,duration=delay,measured_at=when)


class MapContactMotion:
    """Minimap continuity for route planning. Never promote a gap to measured motion."""
    def __init__(self):
        self.samples=deque()
        self.course_velocity=SurfaceCourse()
        self.track_identity=None
        self.last_measured=None
        self.gap_hint=None
        # Unwrapped heading history for a turn rate measured over a longer
        # window than the 3 s speed chord. Torpedo leads run 30-50 s, where an
        # ignored steady turn dominates the miss (training Q: 0.55 deg/s, 5 deg).
        self.headings=deque()
        # Along-track speed history (game s, km/s) for an acceleration estimate; same gap rules.
        self.speeds=deque()
        self.positions=deque()

    TURN_WINDOW_S=10.
    # Training T (2026-12-13): a low-AI Yamato weaves (heading 325 -> 28 -> 18 deg within 40 s).
    # A 20 s window separates a held turn (same rate) from a weave (mean course, little net rate).
    COURSE_WINDOW_S=20.
    COURSE_MIN_SPAN_S=12.
    ACCEL_WINDOW_S=6.
    ACCEL_MIN_SPAN_S=3.

    def acceleration(self,clock,speed_km_s):
        h=self.speeds
        if speed_km_s is not None and (not h or clock>h[-1][0]):h.append((clock,speed_km_s))
        while h and clock-h[0][0]>self.ACCEL_WINDOW_S:h.popleft()
        span=h[-1][0]-h[0][0] if h else 0.
        if len(h)<4 or span<self.ACCEL_MIN_SPAN_S:return None,span
        mt=sum(t for t,_ in h)/len(h);mv=sum(v for _,v in h)/len(h)
        return sum((t-mt)*(v-mv) for t,v in h)/sum((t-mt)**2 for t,_ in h),span
    TURN_MIN_SPAN_S=4.

    def turn_rate(self,clock,heading):
        h=self.headings
        if h:
            heading=h[-1][1]+signed(heading-h[-1][1])
        if not h or clock>h[-1][0]:h.append((clock,heading))
        while h and clock-h[0][0]>self.COURSE_WINDOW_S:h.popleft()
        recent=[r for r in h if clock-r[0]<=self.TURN_WINDOW_S]
        span=recent[-1][0]-recent[0][0] if recent else 0.
        if len(recent)<4 or span<self.TURN_MIN_SPAN_S:
            return None,span,None
        def fit(rows):
            mt=sum(t for t,_ in rows)/len(rows);mh=sum(v for _,v in rows)/len(rows)
            rate=sum((t-mt)*(v-mh) for t,v in rows)/sum((t-mt)**2 for t,_ in rows)
            return rate,max(abs(v-mh-rate*(t-mt)) for t,v in rows)
        rate,residual=fit(recent)
        return rate,span,residual

    def course(self,clock,x,n):
        """Long-window heading rate and mean velocity (chord) for weave detection."""
        h=self.headings;p=self.positions
        if not p or clock>p[-1][0]:p.append((clock,x,n))
        while p and clock-p[0][0]>self.COURSE_WINDOW_S:p.popleft()
        span=min(h[-1][0]-h[0][0] if h else 0.,p[-1][0]-p[0][0] if p else 0.)
        if len(h)<6 or len(p)<6 or span<self.COURSE_MIN_SPAN_S:return None
        mt=sum(t for t,_ in h)/len(h);mh=sum(v for _,v in h)/len(h)
        rate=sum((t-mt)*(v-mh) for t,v in h)/sum((t-mt)**2 for t,_ in h)
        elapsed=p[-1][0]-p[0][0]
        return {'turnRateDegS':rate,'spanSeconds':span,
                'eastKmPerSecond':(p[-1][1]-p[0][1])/elapsed,'northKmPerSecond':(p[-1][2]-p[0][2])/elapsed}

    def local_drift(self,clock):
        """Independent chords for near torpedo lead, including repeated map samples.

        A pair of 3 s endpoints can contain three or four actual minimap
        updates. Fit all positions. Use short and medium heading trends to
        distinguish a new turn from an old one that is unwinding.
        """
        recent=[p for p in self.positions if clock-p[0]<4.5]
        short=[p for p in self.headings if clock-p[0]<2.2]
        medium=[p for p in self.headings if clock-p[0]<5.]
        if (len(short)<3 or len(recent)<5 or recent[-1][0]-recent[0][0]<2.
                or short[-1][0]-short[0][0]<1. or
                any(b[0]-a[0]>1.1 for a,b in zip(medium,medium[1:]))):
            return None
        def slope(rows,index):
            mid=sum(p[0] for p in rows)/len(rows)
            return sum((p[0]-mid)*(p[index]-rows[0][index]) for p in rows)/sum((p[0]-mid)**2 for p in rows)
        return dict(east=slope(recent,1),north=slope(recent,2),turn=slope(short,1),
                    medium=slope(medium,1),span=recent[-1][0]-recent[0][0])

    def observe(self,clock,x,n,heading,upper,base,previous_clock):
        samples=self.samples
        current=(clock,x,n,heading)
        cap=min(upper,base*1.2) if base and base>0 else upper

        def difference(first):
            elapsed=clock-first[0]
            vx=(x-first[1])/elapsed
            vn=(n-first[2])/elapsed
            angle=math.radians(heading)
            speed=math.copysign(math.hypot(vx,vn)/.0026854,vx*math.sin(angle)+vn*math.cos(angle))
            return speed,signed(heading-first[3])/elapsed,vx,vn

        if samples and clock>samples[-1][0] and (
                clock-samples[-1][0]>3 or
                (previous_clock is not None and samples[-1][0]<previous_clock)):
            # A short loss can provide a coarse drift hint, never a yaw rate.
            # Use it only until fresh measurements take over, without inventing samples.
            gap=clock-samples[-1][0]
            self.gap_hint=None
            if gap<5 and clock-samples[0][0]>=1.5:
                hint=difference(samples[0])[0]
                if abs(hint)<=upper*1.2:
                    self.gap_hint=(clock,math.copysign(min(cap,abs(hint)),hint))
            self.last_measured=None
            samples.clear()
            self.headings.clear()
            self.speeds.clear()
            self.positions.clear()
            self.course_velocity.clear()
        filtered=None
        if not samples or clock>samples[-1][0]:
            filtered=self.course_velocity.observe(clock,x,n,heading)
            samples.append(current)
        while len(samples)>2 and clock-samples[1][0]>3:
            samples.popleft()
        span=clock-samples[0][0]
        measured=False
        state='warming'
        speed=yaw=0.
        vx=vn=rejected=None
        if span>=1.5:
            candidate,turn,east,north=difference(samples[0])
            # The route and final helm check use the same causal estimate.
            # Keep the original short-prefix, gap and rejection semantics.
            if filtered is not None and len(self.course_velocity.samples)>=5:
                east,north=filtered
                ang=math.radians(heading)
                candidate=math.copysign(math.hypot(east,north)/.0026854,
                                        east*math.sin(ang)+north*math.cos(ang))
            self.gap_hint=None
            if abs(candidate)<=upper*1.2:
                speed,yaw,vx,vn=candidate,turn,east,north
                self.last_measured=(clock,speed)
                measured=True
                state='position_difference'
            else:
                rejected=candidate
                self.course_velocity.clear()
                samples.clear()
                samples.append(current)
                span=0.
                state='reanchored_after_out_of_envelope_estimate'
        if not measured:
            if self.last_measured and 0<=clock-self.last_measured[0]<=3:
                speed=self.last_measured[1]
            else:
                if self.gap_hint and 0<=clock-self.gap_hint[0]<1.5:
                    speed=self.gap_hint[1]
                    state='gap_drift_hint'
                if span>=.45:
                    # Repeated map coordinates are not proof of a stop. As new
                    # evidence accumulates, replace the provisional gap average.
                    provisional=difference(samples[0])[0]
                    if 0<abs(provisional)<=upper*1.2:
                        observed=math.copysign(min(cap,abs(provisional)),provisional)
                        weight=span/1.5 if state=='gap_drift_hint' else 1.
                        speed+=weight*(observed-speed)
                        state='blended_map_drift' if weight<1 else 'provisional_map_drift'
        turn,turn_span,turn_residual=self.turn_rate(clock,heading)
        accel,accel_span=self.acceleration(clock,math.hypot(vx,vn) if measured else None)
        course=self.course(clock,x,n)
        estimate={'state':state,'stationaryConfirmed':False,'speedIsMeasured':measured,
            'headingDeg':heading%360,'turnRateDegS':turn,'turnRateSpanSeconds':turn_span,
            'turnRateResidualDeg':turn_residual,
            'accelerationKmS2':accel,'accelerationSpanSeconds':accel_span,'course':course,
            'eastKmPerSecond':vx,'northKmPerSecond':vn,'rejectedSpeedKnots':rejected,
            'speedBoundKnots':upper,'continuousSpanSeconds':span,'continuousSamples':len(samples)}
        if measured and state=='position_difference':
            drift=self.local_drift(clock)
            if drift and math.hypot(drift['east'],drift['north'])<=upper*.0026854*1.2:
                estimate['localDrift']=drift
        return speed,yaw,estimate


class FoundationWorker:
    response_timeout=30.
    def __init__(self,root):
        self.root=Path(root);node=shutil.which('node')
        if not node:raise RuntimeError('Node runtime unavailable')
        self._start([node,str(self.root/'tools/plan_sustained_packet.cjs')])

    def _start(self,command):
        self.process=subprocess.Popen(command,cwd=self.root,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.replies=queue.Queue()
        def read():
            for line in self.process.stdout:self.replies.put(line)
            self.replies.put(None)
        self.reader=threading.Thread(target=read,daemon=True);self.reader.start()
    def request(self,packet):
        if self.process.poll() is not None:raise RuntimeError('foundation worker exited')
        self.process.stdin.write(json.dumps({'packet':packet,'now':packet['gameClock']})+'\n');self.process.stdin.flush()
        try:line=self.replies.get(timeout=self.response_timeout)
        except queue.Empty:
            self.process.kill();self.close()
            raise TimeoutError('foundation worker response timeout')
        if line is None:raise RuntimeError('foundation worker ended without a response')
        return json.loads(line)
    def close(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=5)
        self.reader.join(timeout=1)
        for stream in (self.process.stdout,self.process.stderr):stream.close()


class FoundationReplayBridge:
    offline_only=True
    def __init__(self,root,interval=1.5,*,use_live_weapon_ranges=False,_worker_factory=None):
        self.root=Path(root);self.interval=interval
        if type(use_live_weapon_ranges) is not bool:raise ValueError('explicit live weapon range flag required')
        self.use_live_weapon_ranges=use_live_weapon_ranges
        self._last_weapon_ranges={}
        # Start exactly one child. It can load its modules while the host
        # reads the catalog. No input is submitted until both are ready.
        self.worker=(_worker_factory or FoundationWorker)(root)
        try:
            self.catalog_metadata=load_surface_catalog(self.root)
            self.catalog=self.catalog_metadata['ships']
            self.model=json.loads((self.root/'output/board-planner-input.json').read_text())['model']
        except BaseException:
            self.worker.close()
            raise
        self.context=None;self.history={};self.reloads={};self.commitment=None;self.cached=None;self.last_call=-1e20;self.signature=None
        self.calls=0;self.bank_audit={'samples':0,'mechanical_violations':0};self.initial_sector=None
        self.previous_map_clock=None
        self.ally_history={}

    def close(self):self.worker.close()

    def profile_policy(self,parameter_id):
        f=self.catalog.get(str(parameter_id))
        if f is None:raise ValueError('no tactical fact bundle for '+str(parameter_id))
        kind=f['kind'];torpedoes=bool(f['batteries']['torpedoes'])
        weapons=surface_weapon_summary(f)
        main_range=weapons['main_base_range_km']
        # Preserve the original four's exact policy numbers. A ship with no
        # main battery keeps a positive explicit defensive envelope so it can
        # remain a contact; this does not invent carrier main guns or aircraft.
        effective_range=(main_range*1.5 if main_range is not None else
                         weapons['secondary_base_range_km']*1.5 if weapons['secondary_base_range_km'] is not None else 1.)
        policy={'source':'offline_replay_envelope_v1: explicit conservative assumptions, not observed effective loadout',
            'version':1,'effectiveRangeKm':effective_range,'advantageRangeKm':8 if kind=='Destroyer' else 12.5 if torpedoes else 9,
            'mainMultiplier':.35 if kind=='Destroyer' else .6 if kind=='Cruiser' else 1,
            'closePressure':4 if kind=='Destroyer' and torpedoes else 2 if torpedoes else .5,
            'speedUpperKnots':max(45,f['base_speed_knots']*1.2),'turnRateUpperDegS':3,'accelerationUpperKnotsS':2,
            'torpedoThreatBoundDeclared':torpedoes}
        if not weapons['has_main_battery']:
            policy.update(mainBatteryAvailable=False,aircraftThreatModelled=False,
                effectiveRangeRole='secondary_envelope' if weapons['secondary_base_range_km'] is not None else 'declared_contact_envelope',
                rangeAssumption='secondary base range times 1.5; if absent, explicit 1 km contact envelope, not weapon range')
        return policy

    def observe(self,world,frame,motion,current,assessment,objective,legacy_focus):
        context=world.source_session+'/'+str(world.battle_serial)
        if self.context!=context:
            self.context=context;self.history.clear();self.reloads.clear();self.commitment=None;self.cached=None;self.last_call=-1e20;self.signature=None
            self._last_weapon_ranges={}
            self.previous_map_clock=None
            self.ally_history.clear()
        own=next(s for s in world.ships if s.own);clock=world.game_clock
        width,height=world.map_width_km,world.map_height_km
        if not width or not height:raise ValueError('calibrated map dimensions required')
        enemies=[];retired=[];warming=[];motion_rejections=[]
        for s in world.ships:
            if s.own or s.team_id==own.team_id:continue
            if not s.alive or s.hp==0:retired.append(str(s.entity_id));continue
            if s.map_xy is None or s.heading_degrees is None:continue
            x,n=s.map_xy[0]*width-width/2,(1-s.map_xy[1])*height-height/2
            key=(s.parameter_id,getattr(s,'replicated_entity_id',None),s.team_id,round(width,2),round(height,2))
            track=self.history.get(s.entity_id)
            if track is None or track.track_identity!=key:
                track=self.history[s.entity_id]=MapContactMotion()
                track.track_identity=key
            policy=self.profile_policy(s.parameter_id)
            speed,yaw,estimate=track.observe(clock,x,n,s.heading_degrees,policy['speedUpperKnots'],
                self.catalog[str(s.parameter_id)]['base_speed_knots'],self.previous_map_clock)
            if not estimate['speedIsMeasured']:warming.append(s.entity_id)
            if estimate['rejectedSpeedKnots'] is not None:
                motion_rejections.append({'id':str(s.entity_id),'estimated_speed_knots':estimate['rejectedSpeedKnots'],
                    'bound_knots':policy['speedUpperKnots']*1.2,'source_frame':world.sequence,
                    'action':'reanchor_only_this_contact_keep_observed_position_and_threat'})
            enemies.append({'id':str(s.entity_id),'parameterId':s.parameter_id,'x':x,'n':n,'h':s.heading_degrees%360,
                'speed':speed,'yaw':yaw,'healthFraction':s.hp/s.max_hp if s.hp is not None and s.max_hp else None,
                'hpAbsolute':s.hp,'maxHpObserved':s.max_hp,
                'motionEstimate':estimate,'observedRangeKm':getattr(s,'distance_km',None),
                'observedAt':clock,'policy':policy,
                'baseSpeedKnots':self.catalog[str(s.parameter_id)]['base_speed_knots']})
        self.history={k:v for k,v in self.history.items() if clock-v.samples[-1][0]<5}
        # Use the same continuous ally estimate as the final navigation
        # guard. Preserve the chord for legacy worlds without that signal.
        from .fleet_motion import hull_capsule
        allies=[];ally_history=self.ally_history
        for s in world.ships:
            if s.own or s.team_id!=own.team_id or not s.alive or s.map_xy is None or s.heading_degrees is None:continue
            x,n=s.map_xy[0]*width-width/2,(1-s.map_xy[1])*height-height/2
            history=ally_history.setdefault(s.entity_id,deque())
            if history and (clock-history[-1][0]>3 or
                    (self.previous_map_clock is not None and history[-1][0]<self.previous_map_clock)):
                history.clear()
            if not history or history[-1][0]!=clock:history.append((clock,x,n))
            while len(history)>2 and clock-history[1][0]>3:history.popleft()
            elapsed=clock-history[0][0]
            vx,vn=((x-history[0][1])/elapsed,(n-history[0][2])/elapsed) if elapsed>=1.5 else (0.,0.)
            if math.hypot(vx,vn)>.0026854*45:vx=vn=0.   # outside any hull envelope: keep position only
            course=getattr(s,'allied_course_km_s',None)
            if course is not None and len(course)==2 and all(math.isfinite(v) for v in course):
                vx,vn=course
            allies.append({'id':str(s.entity_id),'x':x,'n':n,'h':s.heading_degrees%360,'vx':vx,'vn':vn,'observedAt':clock,
                           'hull':hull_capsule(getattr(s,'parameter_id',None))})
        self.ally_history={k:v for k,v in ally_history.items() if clock-v[-1][0]<5}
        self.previous_map_clock=clock
        guns={g['index']:g for g in component_rows(frame,'gun') if g.get('type')==0 and type(g.get('index')) is int}
        from .fleet_weapons import battery
        from .ship_identity import SCHLIEFFEN,VON_ZUCKERHOFF,GUNBOATS
        from .fleet_loadout import fire_profile
        armament=battery(own.parameter_id)
        reviewed=armament['main']
        open_water=own.parameter_id in GUNBOATS
        proof=getattr(getattr(self,'fleet_models',None),'proof',None)
        loadout=fire_profile(proof,frame)
        expected=set(range(len(reviewed)))
        if set(guns)!=expected:raise ValueError('complete own main gun observations required')
        # The legacy board stores HP3,HP4,HP2,HP1; extracted fleet
        # batteries use the HUD fore-to-aft order and are matched by position.
        indices=(2,3,1,0) if own.parameter_id in (SCHLIEFFEN,VON_ZUCKERHOFF) else range(len(reviewed))
        bank=[]
        for index in indices:
            m=reviewed[index]
            if ('x' in guns[index] and 'y' in guns[index] and
                    any(abs(a-b)>.001 for a,b in zip((guns[index]['x'],guns[index]['y']),m['position']))):
                raise ValueError('main mount does not match own HUD slot')
            delay=loadout['mainPeriod'] if loadout else m['reload']
            g=guns[index];raw=g.get('yaw')
            if not isinstance(raw,(int,float)):raise ValueError('recorded gun yaw unavailable')
            yaw=signed(math.degrees(raw)-motion.heading_deg-m['base']);self.bank_audit['samples']+=1
            if m['sector'][0]!=m['sector'][1] and not m['sector'][0]-.6<=yaw<=m['sector'][1]+.6:self.bank_audit['mechanical_violations']+=1
            reload=self.reloads[index]=mount_reload(g,index,clock,delay,self.reloads.get(index))
            bank.append({'yaw':yaw,'readyAt':reload['ready'],'available':reload['state'] in (1,3),
                         'reloadSeconds':reload['duration']})
        seed=None
        # Old snapshots may contain a rounded on-axis track that the planner
        # cannot accept. Forget that advisory intent, keeping real observations.
        if self.commitment and self.commitment.get('mode')=='track' and self.commitment.get('angle') in (0,180):
            self.commitment=None
            self.cached=None
        if not open_water and (self.commitment is None or self.commitment.get('target') is None) and enemies:
            locks=[]
            for s in world.ships:
                flags=frame.get('components',{}).get('visible_entities',{}).get(str(s.entity_id),{}).get('target',{}).get('flags',0)
                if s.entity_id!=own.entity_id and flags&1 and any(e['id']==str(s.entity_id) for e in enemies):locks.append(s.entity_id)
            selected=locks[0] if len(locks)==1 else None
            yaw0=math.degrees(guns[0]['yaw']);relative=signed(yaw0-motion.heading_deg)
            side=1 if relative>=0 else -1
            if selected is None:
                candidates=[e for e in enemies if signed(math.degrees(math.atan2(e['x']-(motion.x-width/2),e['n']-(motion.north-height/2)))-motion.heading_deg)*side>5]
                if candidates:selected=int(min(candidates,key=lambda e:abs(signed(math.degrees(math.atan2(e['x']-(motion.x-width/2),e['n']-(motion.north-height/2)))-yaw0)))['id'])
            if selected is not None:
                self.commitment={'battleId':context,'target':str(selected),'side':side,'mode':'track','angle':40 if abs(relative)<90 else 140,'gear':current.telegraph}
                seed={'target':selected,'side':side,'source':'unique recorded target flag' if len(locks)==1 else 'closest visible target to recorded fore-turret direction'}
                self.initial_sector=seed
        range_provenance=None;main_range=16.;secondary_range=12.5
        if open_water:
            main_range=armament['main_range_m']*.001*(loadout or {}).get('mainRangeScale',1.)
            secondary_range=0.
        fitted=armament.get('hulls',{}).get(loadout['hull']) if loadout else None
        if fitted:
            main_range=fitted['main_m']*.001*loadout['mainRangeScale']
            secondary_range=fitted['secondary_m']*.001*loadout['secondaryRangeScale']
        if self.use_live_weapon_ranges:
            from .own_weapon_ranges import decode_own_weapon_ranges
            proof=decode_own_weapon_ranges(world,frame,clock+world.age_seconds)
            range_provenance={'sourceSequence':world.sequence,'mainKnown':proof.get('main_range_km') is not None,
                'secondaryKnown':proof.get('secondary_range_km') is not None,'observation':proof,
                'planningOnly':True,'releaseAuthority':False,'roles':{}}
            for name in ('main','secondary'):
                value=proof.get(name+'_range_km')
                if value is not None:
                    self._last_weapon_ranges[name]=value;role='fresh_observed_effective_range'
                else:role=('last_observed_planning_only' if name in self._last_weapon_ranges else
                           'fitted_hull_planning_only' if fitted else 'explicit_legacy_planning_assumption')
                range_provenance['roles'][name]=role
            main_range=self._last_weapon_ranges.get('main',main_range)
            secondary_range=self._last_weapon_ranges.get('secondary',secondary_range)
            if loadout and loadout['torpedo'] and proof.get('torpedo_range_km'):
                loadout['torpedo']['rangeKm']=proof['torpedo_range_km']
        meter=observe_meter(frame)
        control=frame['own_ship'].get('fire_control') or {}
        main_id=(control.get('selected_ammo_ids') or {}).get('main')
        detail=(control.get('ammo_parameters') or {}).get('main') or {}
        main_type=detail.get('ammoType','unknown')
        if open_water:
            from .fleet_weapons import shell_type
            if (not shell_type(own.parameter_id,main_id) or main_type!=shell_type(own.parameter_id,main_id)
                    or detail.get('id')!=main_id or (loadout or {}).get('modeConfirmed') is False):
                main_id,main_type=None,'unknown'
        packet={'schema':1,'build':client_profile.build(),'ownParameterId':own.parameter_id,'units':'km_degrees_knots_game_seconds',
            'battleId':context,'sequence':world.sequence,'gameClock':clock,
            'map':{'frame':'centered_east_north_km','calibrationId':world.map_name+f'/{width}/{height}','widthKm':width,'heightKm':height},
            'own':{'x':motion.x-width/2,'n':motion.north-height/2,'h':motion.heading_deg%360,'speed':motion.speed_knots,
                'speed_source':motion.speed_source,'n_points':motion.n_points,'hudSpeed':getattr(world,'speed_knots',None),'obstructed':motion.obstructed,
                'rudder':max(-1.,min(1.,motion.rudder_fraction)),'yaw':motion.yaw_rate_deg_s,'power':motion.engine_power,'gear':current.telegraph,'down':motion.engine_downshift,
                'enginePreviousGear':motion.engine_previous_gear,'courseSlip':motion.course_slip_deg,
                'turnDrag':motion.turn_drag_fraction,'cruising':motion.engine_cruising,
                'boostRemainingS':getattr(motion,'boost_remaining_s',None),
                'rebuilding':getattr(motion,'engine_rebuilding',False)},
            'healthFraction':own.hp/own.max_hp,'mainRangeKm':main_range,'secondaryRangeKm':secondary_range,
            'ownWeaponRanges':range_provenance,'combatInstruction':meter,'armament':loadout,
            'mainAmmo':main_type,
            'bank':bank,'bankObservedAt':clock,
            'mainAmmoId':main_id,
            'applied':{'gear':current.telegraph,'rudder':current.rudder},'visibleEnemies':enemies,'visibleAllies':allies,'confirmedRemovedIds':retired,
            'commitment':self.commitment,'navigationObjective':{'x':objective[0]-width/2,'n':objective[1]-height/2},
            'navigationClearanceKnown':False,'mountBindingVerified':False,'modelScopeValidated':False}
        tube_ui=torpedo_ui_snapshot(frame,world.sequence,None)
        packet['readyTorpedoLaunchers']=tube_ui['ready_launchers']
        if (tube_ui.get('selected_weapon') or {}).get('name')=='TORPEDO':
            entities=(frame.get('components') or {}).get('visible_entities') or {}
            marks=[]
            for enemy in enemies:
                flags=(entities.get(str(enemy['id']),{}).get('target') or {}).get('flags')
                if type(flags) is int and flags&4:marks.append(str(enemy['id']))
            if len(marks)==1:packet['torpedoViewTarget']=marks[0]
        packet['torpedoModuleOrigins']={}
        own_position=frame.get('own_ship',{}).get('position') or {}
        scale=getattr(world,'native_unit_km',None)
        if (type(scale) in (int,float) and math.isfinite(scale) and scale>0 and
                all(type(own_position.get(k)) in (int,float) and math.isfinite(own_position[k]) for k in ('x','z'))):
            for tube in tube_ui.get('launchers',[]):
                centre=tube.get('module_centre_native')
                if centre and tube['index'] in tube_ui['ready_launchers']:
                    packet['torpedoModuleOrigins'][str(tube['index'])]=dict(
                        x=packet['own']['x']+(centre['x']-own_position['x'])*scale,
                        n=packet['own']['n']+(centre['z']-own_position['z'])*scale)
        selected_ammo=(frame.get('own_ship',{}).get('fire_control') or {}).get('selected_ammo_ids') or {}
        packet['torpedoAmmoId']=selected_ammo.get('torpedoes')
        # Hull posture for a torpedo engagement changes navigation; only a runtime that may also
        # release torpedoes (training scope 'torpedo_trial') enables it.
        packet['torpedoPostureAuthorized']=bool(getattr(self,'torpedo_posture_authorized',False)
                                                     and battery(own.parameter_id)['torpedo'])
        nearby=[]
        close_battleships=[]
        for e in enemies:
            facts=self.catalog[str(e['parameterId'])]
            d=math.hypot(e['x']-packet['own']['x'],e['n']-packet['own']['n'])
            observed=e['observedRangeKm']
            if (facts['kind']=='Battleship' and 0<d<=4 and
                    type(observed) in (float,int) and 0<observed<=4):
                relative=signed(math.degrees(math.atan2(e['x']-packet['own']['x'],e['n']-packet['own']['n']))-packet['own']['h'])
                side=0 if d==0 or abs(relative)<=1e-8 or abs(relative)>=180-1e-8 else (1 if relative>0 else -1)
                close_battleships.append((e['id'],side))
            if facts['kind'] not in ('Destroyer','Cruiser','Submarine') or not facts['batteries']['torpedoes'] or d>7:continue
            toward=math.degrees(math.atan2(packet['own']['x']-e['x'],packet['own']['n']-e['n']))
            angle=abs(signed(e['h']-toward))
            nearby.append((e['id'],'toward' if angle<=60 else 'away' if angle>=120 else 'crossing',d<=3))
        physical_contact=getattr(self,'shore_contact_observation',None)==(world.source_session,world.battle_serial,world.sequence)
        if physical_contact:packet['own']['confirmedShoreContact']=True
        # Recompute eligibility immediately at the range boundary and when the
        # available racks change. Only contacts currently in range need rack updates.
        torpedo_status=(tuple(sorted(close_battleships)),tuple(sorted(packet['readyTorpedoLaunchers'])),
                        packet['torpedoAmmoId'],packet.get('torpedoViewTarget')) if close_battleships else None
        signature=(tuple(sorted(e['id'] for e in enemies)),tuple(sorted(retired)),tuple(sorted(nearby)),
            motion.obstructed,physical_contact,torpedo_status,
            (loadout['auxiliaryActive'],loadout['rotationScale'],loadout['hull']) if loadout else None,
            (meter['active'],meter['ready']) if meter else None,
            main_range,secondary_range,range_provenance['mainKnown'] if range_provenance else None,
            range_provenance['secondaryKnown'] if range_provenance else None)
        # A DD can cross the priority boundary in one observation.
        # Fresh movement and shot arrivals have the same cadence priority.
        refreshed=open_water or self.cached is None or clock-self.last_call>=self.interval or signature!=self.signature or bool(
            close_battleships and packet.get('torpedoViewTarget') and self.cached.get('sourceSequence')!=world.sequence)
        if refreshed:
            self.cached=None
            proposal=self.worker.request(packet);self.calls+=1
            if proposal['status']!='planning_proposal':raise ValueError('foundation rejected recorded observation: '+proposal.get('error','unknown'))
            self.last_call=clock;self.signature=signature
            self.cached=proposal;self.commitment={**proposal['tactical'],'battleId':context}
        proposal=self.cached
        visible_ids={e['id'] for e in enemies};target=proposal['execution']['fireTarget']
        focus=int(target) if target in visible_ids else None
        steer=proposal['execution']['steeringProposal']
        return {'mode':'offline_foundation','focus_id':focus,'legacy_focus_id':legacy_focus,'refreshed':refreshed,'proposal':proposal,
            'suggested_controls':{'telegraph':steer['gear'],'rudder':steer['rudder']},
            'observed_own':packet['own'],'observed_enemies':enemies,'confirmed_removed':retired,
            'initial_sector':self.initial_sector,'warming_enemy_motion_ids':warming,'bank_interpretation_verified':False,
            'enemy_motion_rejections':motion_rejections,
            'own_weapon_ranges':range_provenance,'effective_armament':loadout,
            'recorded_mount_states':bank,'execute':False,'weapon_release_authorized':False}
