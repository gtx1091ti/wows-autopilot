"""Per-order battery policy from current UI, never a ballistic permission.

The observed hull supplies mount count and barrels per mount;
no unverified static hardpoint/yaw mapping is used to authorize a gun or ETA.
"""
from copy import deepcopy
from math import isfinite
from .fleet_weapons import fire_preferences
from .ship_identity import SCHLIEFFEN,supported_ship


MAIN_GUN_IDS=(0,256,512,768)


def number(value):
    return type(value) in (int,float) and isfinite(value)


def observed_battery(ui):
    if not isinstance(ui,dict) or ui.get('state')!='decoded_ui_observation' or ui.get('build')!='13699633' or ui.get('missing'):
        return None
    guns=ui.get('guns',[])
    ship=ui.get('own_parameter_id',SCHLIEFFEN)
    if not supported_ship(ship):return None
    count,barrels=fire_preferences(ship)
    expected=tuple(i<<8 for i in range(count))
    if not isinstance(guns,list) or len(guns)!=count:return None
    rows={g.get('ui_gun_id'):g for g in guns}
    if set(rows)!=set(expected):return None
    states={1:'READY',2:'WORK',3:'RELOAD',4:'SWITCHING_AMMO',5:'RELOAD_STOPPED',6:'CHARGE',
            7:'CRITICAL',8:'DESTROYED',9:'SWITCHING_CRITICAL',10:'DISABLED',11:'BROKEN',12:'OVERHEATED'}
    if any(g.get('state_code') not in states or states[g['state_code']]!=g.get('state_name') for g in rows.values()):return None
    operational=tuple(i for i in expected if rows[i]['state_name']!='DESTROYED')
    loaded=tuple(i for i in operational if rows[i]['state_name']=='READY' and i in ui.get('ready_ui_gun_ids',[]))
    aimed=tuple(i for i in loaded if i in ui.get('ui_ready_and_aimed_gun_ids',[]) and rows[i].get('aim_ready_from_ui') is True)
    return {'rows':rows,'barrels':barrels,'operational':operational,'loaded':loaded,'aimed':aimed}


class MainFirePolicy:
    def __init__(self,max_wait_seconds=2.):
        if not number(max_wait_seconds) or not 0<=max_wait_seconds<=2:
            raise ValueError('main battery wait must remain within two seconds')
        self.max_wait=max_wait_seconds;self.key=None;self.wait_started=None
        self.switched=False;self.revision=0;self.signature=None;self.report=None

    def confirmed_input(self):
        # A newly available remainder is a new waiting decision. Do not carry
        # an old two-second wait through an entire reload and thereby skip a
        # useful short wait when the other mounts are about to finish.
        self.wait_started=None;self.switched=False

    def refresh(self,proposal,world,ui,now_game,*,target_id,order_expires_at,reload_observation=None,unconfirmed_gun_ids=()):
        context=(world.source_session,world.battle_serial)
        if (not isinstance(proposal,dict) or proposal.get('status')!='planning_proposal' or
                proposal.get('battleId')!=context[0]+'/'+str(context[1]) or
                type(proposal.get('sourceSequence')) is not int or not 0<=proposal['sourceSequence']<=world.sequence or
                (proposal.get('execution') or {}).get('fireTarget')!=str(target_id)):
            raise ValueError('battery policy must belong to accepted strategic main target')
        side=(proposal.get('tactical') or {}).get('side')
        if type(side) is not int or side not in (-1,1):raise ValueError('declared firing side required')
        if (not number(now_game) or not number(order_expires_at) or
                not number(proposal.get('issuedAt')) or not number(proposal.get('expiresAt'))):
            raise ValueError('finite original main-order lease required')
        expiry=min(order_expires_at,proposal['expiresAt'])
        # Waiting for more mounts is a per-target budget. A new maneuver side
        # invalidates the shot candidate through its revision, not the clock.
        key=(*context,target_id)
        if key!=self.key:
            self.switched=self.key is not None and self.key[:2]==context and self.key[2]!=target_id
            self.key=key;self.wait_started=None
        battery=observed_battery(ui)
        stamp=ui.get('weapon_observed_at',ui.get('observed_at')) if isinstance(ui,dict) else None
        valid=(battery is not None and ui.get('context')==context[0]+'/'+str(context[1]) and
               ui.get('source_frame')==world.sequence and number(stamp) and 0<=now_game-stamp<=.75 and
               proposal['issuedAt']<=now_game<=expiry and not (proposal.get('strategy') or {}).get('withholdMainForEmergency'))
        operational=battery['operational'] if battery else MAIN_GUN_IDS
        aimed=tuple(i for i in battery['aimed'] if i not in unconfirmed_gun_ids) if valid else ()
        barrels=battery['barrels'] if battery else 2
        minimum_partial=min((4+barrels-1)//barrels,len(operational)) if operational else 1
        mode='full';minimum=max(1,len(operational));allowed=False;reason='waiting_for_current_main_ui'
        wait_elapsed=max(0.,now_game-self.wait_started) if self.wait_started is not None else 0.
        eta=None
        if valid and operational and set(aimed)==set(operational):
            allowed=True;reason='all_operational_main_mounts_ready';self.wait_started=None;self.switched=False
        elif valid and aimed:
            if self.wait_started is None:self.wait_started=now_game
            wait_elapsed=now_game-self.wait_started
            missing=[i for i in operational if i not in aimed]
            r=reload_observation
            if (isinstance(r,dict) and r.get('state')=='decoded_reload_observation' and r.get('unit_semantics_verified') is True and
                    tuple(r.get('context',()))==context and r.get('own_id')==world.own_id and r.get('source_frame')==world.sequence and
                    number(r.get('observed_at')) and 0<=now_game-r['observed_at']<=.75):
                values=r.get('remaining_seconds_by_gun') or {}
                remaining=[values.get(i,values.get(str(i))) for i in missing]
                # A reload countdown says nothing about an unaligned turret's
                # traverse time. Only already-aligned reloading guns qualify.
                if (all(battery['rows'][i]['state_name']=='RELOAD' and battery['rows'][i].get('aim_ready_from_ui') is True for i in missing) and
                        all(number(v) and 0<=v<=120 for v in remaining)):
                    eta=max(remaining,default=0.)
            trim=(proposal.get('strategy') or {}).get('postureTrim') or {}
            defensive=(trim.get('target')==str(target_id) and
                       trim.get('reason') in ('slow_hold','slow_reduce_peak'))
            brief=(not defensive and eta is not None and 0<eta<=self.max_wait-wait_elapsed)
            if brief:reason='bounded_wait_for_combined_salvo'
            else:
                mode='opportunistic';minimum=1 if len(aimed)==1 else minimum_partial;allowed=True
                blocked=any(battery['rows'][i].get('invalid') is True or battery['rows'][i].get('unreachable') is True for i in missing)
                reason=('defensive_partial_ready' if defensive else 'target_changed' if self.switched else 'current_alignment_unavailable' if blocked else
                        'verified_reload_wait_exceeds_budget' if eta is not None and eta>self.max_wait else 'no_verified_imminent_combined_salvo' if eta is None else 'bounded_full_battery_wait_exhausted')
        elif valid:reason='insufficient_ready_aligned_barrels'
        signature=(key,side,mode,minimum,tuple(operational))
        if signature!=self.signature:self.revision+=1;self.signature=signature
        self.report={'schema':1,'mode':mode,'reason':reason,'revision':self.revision,'context':list(context),
            'target_id':target_id,'side':side,'source_frame':world.sequence,'issued_at':proposal['issuedAt'],'expires_at':expiry,
            'order_source_frame':proposal['sourceSequence'],
            'minimum_ready_guns':minimum,'operational_gun_ids':list(operational),'ready_aligned_gun_ids':list(aimed),
            'may_prepare_final':allowed,'max_wait_seconds':self.max_wait,'wait_started_at':self.wait_started,
            'wait_elapsed_seconds':wait_elapsed,'verified_missing_reload_seconds':eta,
            'preferred_minimum_barrels':min(4,len(operational)*barrels),'minimum_barrels_policy':minimum*barrels,
            'barrels_per_observed_mount':barrels,
            'barrel_count_basis':'bound own GameParams battery and complete live UI IDs',
            'static_traverse_eta_used':False,'weapon_release_authorized':False}
        return deepcopy(self.report)
