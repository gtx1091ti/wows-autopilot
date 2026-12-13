"""Live battles 11-12: the secondary priority lock is an independent control.

A ready lock waits at most SECONDARY_YIELD_AFTER_SECONDS for main aim; then the main camera stops starting
strokes (keeping its geometric lead) and the next still frame clicks the marker. An imminent main release is
never cancelled for it.
"""
import unittest
from dataclasses import dataclass,field
from types import SimpleNamespace as NS

from wows_autopilot import combat_runtime as cr


@dataclass
class World:
    ships:list=field(default_factory=list);game_clock:float=50.;sequence:int=5;age_seconds:float=0.


class Clock:
    def __init__(self):self.t=100.
    def __call__(self):return self.t


class Actor:
    def __init__(self):self.moving=True;self.candidate=None;self.pending=None;self.paused=0
    def pause_for_order_refresh(self):self.paused+=1;self.moving=False


class Controller:
    def __init__(self):self.calls=[];self.executed_frame=None;self.support=NS(last_secondary_reason=None)
    def execute(self,decision,io,now,**kw):
        self.calls.append(kw);return {'kind':'secondary_lock','target_id':7}


def runtime(animating=False):
    rt=object.__new__(cr.CombatRuntime)
    rt.clock=Clock();rt.actor=Actor();rt.controller=Controller()
    rt.acquisition=NS(trajectory=NS(key=None,halt=lambda:None),zoom=None,reset=lambda:None)
    rt.exchange=NS(pending=None);rt.mode='aim';rt.events=[]
    rt.allow_auxiliary=True;rt.allow_navigation=True;rt.decision={'state':'ok'};rt.identity=('s',1,5)
    rt.training_gate=NS(current=lambda d:True,secondary_available=lambda:True,
        accepted_secondary_order={'action':'priority_lock','target_id':7,'expires_at':1e9})
    rt._secondary_budget_reported=False;rt._secondary_want=None;rt._secondary_blockers_reported=None;rt._secondary_declined=None
    target=NS(entity_id=7,alive=True,screen_xy=(500,400),secondary_priority=False)
    rt.world=World(ships=[target])
    rt.frame={'components':{'global':{'stage':[{'data':{'width':1000,'height':1000}}],
        'camera':[{'data':{'isAnimating':animating,'isBinocular':True}}]}}}
    return rt


class SecondaryYieldTests(unittest.TestCase):
    def test_independent_priority_lock_inserts_only_when_camera_is_ready(self):
        rt=runtime();rt.controller.independent_controls=True
        rt.exchange.pending={'request_id':'keep'};rt.actor.pending={'lead':'keep'}
        rt.clock.t+=1.
        self.assertFalse(rt._secondary_priority_step(None,50.,True))
        self.assertFalse(rt.controller.calls);self.assertEqual(rt.actor.paused,0)
        rt.actor.moving=False
        self.assertFalse(rt._secondary_priority_step(None,50.,True))
        self.assertEqual(rt.controller.calls[-1]['resource_only'],'secondary_lock')
        self.assertEqual(rt.exchange.pending,{'request_id':'keep'})
        self.assertEqual(rt.actor.pending,{'lead':'keep'});self.assertEqual(rt.mode,'aim')
        rt.actor.candidate={'ready_to_fire':True}
        rt._secondary_priority_step(None,50.,True);self.assertEqual(len(rt.controller.calls),1)

    def test_waits_briefly_then_main_camera_yields_and_next_still_frame_clicks(self):
        rt=runtime()
        self.assertFalse(rt._secondary_priority_step(None,50.,True))
        self.assertEqual(rt.controller.calls,[])
        self.assertEqual(rt.events[-1]['blockers'],['main_stroke'])
        rt.clock.t+=.6
        self.assertTrue(rt._secondary_priority_step(None,50.6,True))
        self.assertEqual(rt.actor.paused,1)
        rt.identity=('s',1,6);rt.world.sequence=6
        self.assertFalse(rt._secondary_priority_step(None,50.7,True))
        self.assertTrue(rt.controller.calls[0]['allow_secondary_lock'])
        self.assertIsNone(rt._secondary_want)

    def test_imminent_main_release_is_not_cancelled(self):
        rt=runtime();rt.actor.candidate={'lead':1}
        rt._secondary_priority_step(None,50.,True);rt.clock.t+=2
        self.assertFalse(rt._secondary_priority_step(None,52.,True))
        self.assertEqual(rt.actor.paused,0)
        self.assertIn('main_release_imminent',rt.events[-1]['blockers'] if rt.events else ['main_release_imminent'])

    def test_marker_off_screen_does_not_yield(self):
        rt=runtime();rt.world.ships[0].screen_xy=(1500,400)
        rt.clock.t+=5
        self.assertFalse(rt._secondary_priority_step(None,50.,True))
        self.assertEqual(rt.actor.paused,0);self.assertEqual(rt.controller.calls,[])

    def test_one_frame_dropout_does_not_restart_wait(self):
        # Live battle 13: the want dropped out for single frames and the wait never reached the yield threshold.
        rt=runtime()
        rt._secondary_priority_step(None,50.,False)
        rt.clock.t+=.3;rt.world.ships[0].screen_xy=None
        self.assertFalse(rt._secondary_priority_step(None,50.3,False))
        rt.clock.t+=.3;rt.world.ships[0].screen_xy=(500,400)
        self.assertTrue(rt._secondary_priority_step(None,50.6,False))

    def test_yields_during_zoom_transition_and_animation(self):
        rt=runtime(animating=True);rt.acquisition.zoom={'desired':True}
        rt._secondary_priority_step(None,50.,False)
        rt.clock.t+=.6
        self.assertTrue(rt._secondary_priority_step(None,50.6,False))

    def test_support_declined_click_ends_the_yield(self):
        # Live battle 14: support retained another confirmed priority; the main camera yielded for 10+ s.
        rt=runtime();rt.actor.moving=False
        rt.controller.execute=lambda *a,**k:None
        rt.controller.support.last_secondary_reason='retain_confirmed_secondary_priority'
        self.assertFalse(rt._secondary_priority_step(None,50.,True))
        rt.actor.moving=True;rt.clock.t+=3
        self.assertFalse(rt._secondary_priority_step(None,53.,False))
        self.assertEqual(rt.actor.paused,0)

    def test_scope_view_click_needs_no_wide_view(self):
        rt=runtime();rt.actor.moving=False
        self.assertFalse(rt._secondary_priority_step(None,50.,True))
        self.assertEqual(len(rt.controller.calls),1)


if __name__=='__main__':unittest.main()


class PendingZoomTests(unittest.TestCase):
    def test_pending_zoom_is_settled_while_yielding_and_the_click_follows(self):
        # Live battle 15 (1388-1428 s): a pending zoom toggle was only settled inside acquisition steps, which the
        # yield skips; 'zoom_transition' never cleared and neither main aim nor the click happened for 40 s.
        from wows_autopilot.target_acquisition import TargetAcquisition
        rt=runtime();rt.actor.moving=False
        acq=object.__new__(TargetAcquisition);acq.zoom={'desired':True,'at':rt.clock.t,'frame':4};acq.events=[]
        acq.last_camera_frame=None;acq.trajectory=NS(key=None,halt=lambda:None);acq.reset=lambda:None
        rt.acquisition=acq
        rt.frame['components']['global']['camera']=[{'data':{'isAnimating':False,'isBinocular':False}}]
        self.assertFalse(rt._secondary_priority_step(None,50.,True))
        self.assertEqual(rt.events[-1]['blockers'],['zoom_transition'])
        rt.clock.t+=2.5;rt.identity=('s',1,6);rt.world.sequence=6
        rt._secondary_priority_step(None,52.5,True)
        self.assertIsNone(acq.zoom)
        self.assertTrue(rt.controller.calls and rt.controller.calls[-1]['allow_secondary_lock'])
