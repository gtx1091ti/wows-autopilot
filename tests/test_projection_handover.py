"""A renewal may reuse anchors. It must never reuse a camera or firing tick."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from tests import test_projection_map_probe as fixtures
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.moving_aim_request import ProjectionExchange


class ProjectionHandoverTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'projection-request.json'
        self.clock=[0.]
        for stub in (patch('time.monotonic',lambda:self.clock[0]),
                     patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))})):
            stub.start()
            self.addCleanup(stub.stop)
        self.f=fixtures.ProjectionMapProbeTests().fixture(tmp.name,self.clock)
        self.api=self.f.scope
        self.api['projection_target_reference']=lambda key,_:dict(
            state='observed',target_ui_id=key,at=self.clock[0])
        self.world=NS(source_session=self.api['SESSION'],battle_serial=self.api['BATTLE_SERIAL'][0],
                      sequence=self.api['SEQUENCE'][0])
        self.exchange=ProjectionExchange('map-probe')
        self.tick=0
        self.first=self.publish(0.)
        self.assertEqual(self.read(0.)['projection']['state'],'waiting_for_ui_projection')
        self.assertIsNotNone(self.accept(self.read(.05)))

    def write(self,request):
        self.path.write_text(json.dumps(request))

    def publish(self,t,shift=0.,target=17,*,stream=True):
        decision=dict(source_frame=self.world.sequence,include_target_reference=True,target_id=target,points={})
        for p in self.f.request['points']:
            v=p['position']
            decision['points'][p['name']]=(v['x']+shift,v['y'],v['z'])
        req=self.exchange.request(self.world,decision,100.+t,stream=stream)
        if req:self.write(req)
        return req

    def read(self,t):
        self.tick+=1
        self.clock[0]=t
        projection=self.api['projection_snapshot'](fast=True)
        common=dict(projection_tick=self.tick,session=self.world.source_session,
                    battle_serial=self.world.battle_serial,capture_id='map-probe',source_frame=self.world.sequence)
        packet=dict(common,projection=projection,game_clock=100.+t)
        if projection['state']=='projected_observations':
            packet['own_weapon']=dict(common,request_id=projection['request_id'],
                    request_source_sequence=projection['source_sequence'],read_started_game_clock=100.+t)
        return packet

    def accept(self,p,delay=.001):
        return self.exchange.accept(p,p['game_clock']+delay,tracking_frame=self.world.sequence)

    def test_different_points_refresh_camera_and_weapon_while_new_anchors_settle(self):
        self.assertIsNone(self.publish(.19,1.))
        self.api['SEQUENCE'][0]+=1
        self.world.sequence+=1
        next_req=self.publish(.24,10.)
        self.assertEqual(next_req['handover_from'],self.first['request_id'])
        self.f.entities[100]['screenPosition'].position.x=800.
        old=self.read(.29)
        self.assertEqual(len(self.f.created),12)
        result=self.accept(old)
        self.assertIs(self.exchange.accepted_request,self.first)
        self.assertEqual(result['decision']['points']['p0'][0],0.)
        self.assertEqual(result['projection']['points'][0]['screen']['position']['x'],800.)
        self.assertEqual(result['projection']['target_reference']['at'],.29)
        self.assertEqual(result['own_weapon']['read_started_game_clock'],100.29)
        self.assertIsNone(self.accept(old))
        self.assertIsNotNone(self.accept(self.read(.304)))
        self.assertIsNone(self.publish(.305,20.))
        result=self.accept(self.read(.34))
        self.assertIs(self.exchange.accepted_request,next_req)
        self.assertEqual(result['decision']['points']['p0'][0],10.)
        self.assertEqual(result['projection']['points'][0]['screen']['position']['x'],970.)
        self.assertNotIn('previous',self.exchange.pending)
        self.assertTrue(all(not self.f.entities[i] for i in self.f.created[:6]))
        old.update(game_clock=100.36,projection_tick=self.tick+1)
        old['own_weapon']['projection_tick']=self.tick+1
        self.assertIsNone(self.accept(old))

    def test_same_points_switch_id_without_touching_owned_components(self):
        req=self.publish(.24)
        self.f.entities[100]['screenPosition'].position.y=507.
        reply=self.accept(self.read(.26))
        self.assertEqual(reply['projection']['request_id'],req['request_id'])
        self.assertEqual(reply['projection']['points'][0]['screen']['position']['y'],507.)
        self.assertEqual(len(self.f.created),6)
        self.assertEqual(self.f.deleted,[])

    def test_missing_or_invalid_candidate_retains_only_unexpired_predecessor(self):
        req=self.publish(.24,10.)
        self.assertIsNotNone(self.accept(self.read(.26)))
        slot=self.f.entities[108]
        row=slot.pop('screenPosition')
        for t in (.30,.34,.39):
            packet=self.read(t)
            self.assertEqual(self.accept(packet)['projection']['request_id'],self.first['request_id'])
            slot['screenPosition']=row
            row.behindCamera=t<.34
            row.position.y=float('nan')
        self.assertIsNone(self.accept(packet,delay=.011))
        self.assertEqual(self.read(.41)['projection']['state'],'waiting_for_ui_projection')
        row.position.y=540.
        self.assertEqual(self.accept(self.read(.46))['projection']['request_id'],req['request_id'])

    def test_partial_ui_allocation_failure_is_isolated_and_retried(self):
        req=self.publish(.24,1.)
        ui=self.api['ui']
        with patch.object(ui,'addScreenPositionComponent',side_effect=RuntimeError('late UI')):
            self.assertEqual(self.accept(self.read(.26))['projection']['request_id'],self.first['request_id'])
            self.assertTrue(all(not self.f.entities[i] for i in self.f.created[6:]))
        self.assertIsNotNone(self.accept(self.read(.30)))
        self.assertEqual(self.accept(self.read(.35))['projection']['request_id'],req['request_id'])

    def test_all_consumers_use_returned_anchor_id_and_contradictions_still_stop(self):
        rt=CombatRuntime.__new__(CombatRuntime)
        rt.world=self.world
        rt.exchange=self.exchange
        rt.mode='aim'
        rt.controller=NS(weapons=NS(require_fast_weapon=True))
        rt.frame={}
        rt.require_viewport_binding=False
        rt.map_calibrator=Mock()
        rt.map_calibrator.observe.return_value={}
        second=self.publish(.24,2.)
        for t,request in ((.26,self.first),(.31,second),(.36,second)):
            self.assertIsNotNone(rt._accept_projection(self.read(t),100.+t))
            self.assertIs(rt.map_calibrator.observe.call_args.kwargs['expected_request'],request)
        rt.map_calibrator.observe.return_value={'invalidates_previous_verification':True}
        with self.assertRaisesRegex(ValueError,'geometry contradicted'):
            rt._accept_projection(self.read(.40),100.40)

    def test_delayed_earlier_bank_and_mixed_callback_cannot_clear_input_fence(self):
        self.publish(.24,2.)
        old=self.read(.26)
        new=self.read(.31)
        self.assertTrue(self.exchange.after_press(self.exchange.pending['context'],100.31))
        self.assertIsNone(self.accept(old,delay=.07))
        self.assertIsNone(self.accept(new,delay=.02))
        valid=self.read(.36)
        for key in ('request_id','projection_tick','source_frame','request_source_sequence',
                    'capture_id','session','battle_serial'):
            bad=deepcopy(valid)
            bad['own_weapon'][key]='other'
            self.assertIsNone(self.accept(bad))
        self.assertIsNotNone(self.accept(valid))

    def test_an_input_after_reservation_also_blocks_pre_press_predecessor(self):
        self.assertTrue(self.exchange.after_press(self.exchange.pending['context'],100.23))
        self.publish(.24,1.)
        self.assertEqual(self.exchange.pending['after_input'],100.23)
        old=self.read(.26)
        self.assertTrue(self.exchange.after_press(self.exchange.pending['context'],100.27))
        self.assertIsNone(self.accept(old,delay=.02))
        self.assertIsNotNone(self.accept(self.read(.275)))

    def test_target_change_or_loss_cannot_borrow_an_older_measurement(self):
        self.publish(.24,2.)
        old=self.read(.26)
        for ref in ({'state':'unavailable'},{'state':'observed','target_ui_id':19}):
            bad=deepcopy(old)
            bad['projection']['target_reference']=ref
            self.assertIsNone(self.accept(bad))
        next_req=self.publish(.27,3.,target=19)
        self.assertNotIn('handover_from',next_req)
        self.assertIsNone(self.accept(old))
        self.assertEqual(self.read(.28)['projection']['state'],'waiting_for_ui_projection')
        self.assertEqual(self.accept(self.read(.33))['context'][-1],19)

    def test_renew_in_quiet_gap_after_a_ready_pair_with_current_anchors(self):
        self.api['SEQUENCE'][0]+=1
        self.world.sequence+=1
        self.assertIsNotNone(self.accept(self.read(.20)))
        self.assertIsNone(self.publish(.21,2.))
        context=self.exchange.pending['context']
        self.assertTrue(self.exchange.after_press(context,100.264))
        self.assertIsNone(self.exchange.renew(self.world,(*context[:2],19),100.270))
        req=self.exchange.renew(self.world,context,100.270)
        self.assertEqual(req['source_sequence'],self.world.sequence)
        self.assertEqual(req['points'][0]['position']['x'],2.)
        self.assertEqual(req['handover_from'],self.first['request_id'])
        self.write(req)
        self.assertIsNone(self.exchange.renew(self.world,context,100.28))
        self.assertEqual(self.accept(self.read(.30))['projection']['request_id'],self.first['request_id'])
        self.assertEqual(self.accept(self.read(.35))['projection']['request_id'],req['request_id'])

    def test_short_lease_cannot_be_extended_to_default_duration_or_revive_after_expiry(self):
        decision=self.exchange.pending['decision']
        self.exchange.pending=None
        active=self.exchange.request(self.world,decision,100.08,lifetime=.12,stream=True)
        self.write(active)
        self.read(.081)
        self.assertIsNotNone(self.accept(self.read(.12)))
        subject=self.exchange.pending['context']
        self.assertIsNone(self.exchange.renew(self.world,subject,100.13))
        renewed=self.exchange.renew(self.world,subject,100.15)
        self.assertEqual(renewed['handover_from'],active['request_id'])
        self.assertAlmostEqual(renewed['expires_at_game_clock'],100.27)
        self.write(renewed)
        self.assertIsNotNone(self.accept(self.read(.18)))
        self.assertIsNone(self.exchange.renew(self.world,subject,100.28))

    def test_earlier_id_cannot_rewind_staged_points(self):
        current=self.publish(.24,10.)
        self.assertIsNotNone(self.accept(self.read(.26)))
        self.write(self.first)
        self.assertEqual(self.read(.27)['projection']['state'],'unavailable')
        self.write(current)
        self.assertEqual(self.accept(self.read(.32))['projection']['request_id'],current['request_id'])

    def test_idle_poll_cannot_rebuild_from_stale_data_or_delay_a_pending_pair(self):
        rt=CombatRuntime.__new__(CombatRuntime)
        rt.exchange=self.exchange
        rt.world=self.world
        rt.mode='aim'
        rt.controller=NS(weapons=NS(require_fast_weapon=True))
        rt.actor=NS(candidate=None,_staged=None)
        rt.publish=Mock()
        subject=self.exchange.pending['context']
        rt._renew_scope_points(subject,100.26)
        rt.publish.assert_not_called()
        self.assertIsNotNone(self.accept(self.read(.27)))
        rt.actor._staged=object()
        rt._renew_scope_points(subject,100.275)
        rt.publish.assert_not_called()
        rt.actor._staged=None
        rt._renew_scope_points(subject,100.28)
        rt.publish.assert_called_once()
        self.assertIsNone(self.exchange.renew(self.world,subject,100.80))

    def test_one_shot_or_stale_frame_does_not_share_a_generation(self):
        self.assertIsNone(self.publish(.25,stream=False))
        self.api['SEQUENCE'][0]+=2
        self.world.sequence+=2
        self.assertIsNone(self.accept(self.read(.26)))
        self.assertNotIn('handover_from',self.publish(.27,1.))
        self.assertEqual(self.read(.28)['projection']['state'],'waiting_for_ui_projection')

    def test_ownership_bounded_across_many_handoffs_and_teardown(self):
        foreign=self.f.entities[7].copy()
        for i in range(1,7):
            t=i*.25
            next_req=self.publish(t,i)
            self.assertIsNotNone(self.accept(self.read(t+.02)))
            self.assertIsNotNone(self.accept(self.read(t+.07)))
            self.assertIs(self.exchange.accepted_request,next_req)
        self.assertEqual(len(self.f.created),12)
        self.assertEqual(self.f.collections,['screenPosition']*13)
        self.publish(1.75,100.)
        self.read(1.78)
        self.api['clear_projection']()
        self.assertTrue(all(not self.f.entities[i] for i in self.f.created))
        self.assertEqual(foreign,self.f.entities[7])
        self.assertIsNone(self.api['ACTIVE_PROJECTION'][0])
        self.assertIsNone(self.api['NEXT_PROJECTION'][0])
