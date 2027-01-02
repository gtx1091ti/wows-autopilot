"""The retained entity crossed a battle, but the survey window did not."""
import copy
import unittest
from tests import test_port_preparation as dock, test_daily_duty as duty
from wows_autopilot.port_observation import inspect_port, inspect_continuation, known_survey
from wows_autopilot.continuation import review_open_exit, review_terminal
from wows_autopilot.ship_identity import LATOUCHE_TREVILLE


class RetainedRadioTests(unittest.TestCase):
    def setUp(self):
        t=dock.PreparePortTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.mode.update(duty.mode_row(1))
        t.ship(LATOUCHE_TREVILLE)
        t.fields['surveyData']=dict(state='observed',count=1,
            rows=[dict(type='radio',satisfaction_prompt=True,answered=False)])
        t.publish()
        end=dict(copy.deepcopy(t.change),seq=16334,at=199.)
        f=end['fields']
        f['battleResultsStructured']=dict(state='observed',count=1,rows=[dict(shipId=LATOUCHE_TREVILLE)])
        f['webBrowserGlobalState']=dict(state='empty',count=0)
        f['gamefaceGlobalState']=dict(state='observed',count=1,rows=[dict(gamefaceHasControl=False)])
        results=dict(copy.deepcopy(end),seq=15893,at=151.)
        z=results['fields']
        z['windowManager']['rows'][0]['windows']={'top':'ResultsScreen','count':1}
        z['port_routes']['flags']={k:False for k in z['port_routes']['flags']}
        first=dict(seq=15892,at=150.025,fields=dict(surveyData=copy.deepcopy(f['surveyData'])))
        self.packet=dict(session=0.,schema=1,read_only=True,in_battle=False,battle_serial=19,at=210.,seq=16500,
            changes=[first,results,end],transitions=[
              dict(kind='quit',serial=18,at=70.),dict(kind='shown',serial=19,at=80.),
              dict(kind='end',serial=19,at=149.),dict(kind='quit',serial=19,at=150.)],
            ui_incidents=[
              dict(kind='survey_window',serial=18,in_battle=False,seq=15602,at=74.),
              dict(kind='survey_entity_only',serial=18,in_battle=False,seq=15605,at=75.),
              dict(kind='survey_entity_only',serial=19,in_battle=False,seq=15892,at=150.025)])

    def inspect(self,state):
        return inspect_port(state,session=0.,now=state['at'],build='13699633',duty_mode=1)

    def test_19th_game_retains_prior_entity_on_results_and_in_port(self):
        for num,phase in [(2,'results'),(3,'port_candidate')]:
            p=dict(self.packet,changes=self.packet['changes'][:num])
            v=self.inspect(p)
            self.assertEqual(v['phase'],phase,v)
            self.assertTrue(v.get('closed_survey_retained'))
            self.assertFalse(v['inputs_allowed'])
            self.assertFalse(known_survey(p))

    def test_lost_or_changed_evidence_still_blocks(self):
        p=self.packet
        for age in (0,.51,1.02,1.53,2.04,2.55):
            q=dict(p,at=199.+age,seq=16334+int(2*age))
            v=self.inspect(q)
            self.assertEqual((v['phase'],v['reason']),('transition','survey_settling'))
            self.assertFalse(v['inputs_allowed'])
        for bad in (dict(at=201.),dict(last_disconnect_seq=15610),
                    dict(ui_incidents=p['ui_incidents'][-1:]),dict(transitions=p['transitions'][-1:]),
                    dict(ui_incidents=p['ui_incidents']+[dict(kind='survey_clear',serial=19,
                        in_battle=False,seq=16333,at=198.)]),dict(changes=p['changes'][1:]),
                    dict(battle_serial=20)):
            q=dict(p,**bad)
            self.assertFalse(self.inspect(q).get('closed_survey_retained'),bad)
        for key,value in [('type','text'),('satisfaction_prompt',False),('answered',True)]:
            q=copy.deepcopy(p)
            q['changes'][0]['fields']['surveyData']['rows'][0][key]=value
            self.assertEqual(self.inspect(q)['reason'],'surveyData')
        for k in ('serial','seq','at'):
            q=copy.deepcopy(p)
            q['ui_incidents'][1][k]=None
            self.assertEqual(self.inspect(q)['reason'],'surveyData')

    def test_current_popup_and_covered_controls_win(self):
        p=copy.deepcopy(self.packet)
        f=p['changes'][-1]['fields']
        f['windowManager']['rows'][0]['windows']['top']='InGameSurveyWindow'
        self.assertEqual(self.inspect(p)['reason'],'surveyData')
        self.assertTrue(known_survey(p))
        f['gamefaceGlobalState']['rows'][0]['gamefaceHasControl']=True
        self.assertEqual(self.inspect(p)['phase'],'overlay')
        self.assertFalse(known_survey(p))

    def test_ring_rollover_requires_continuity_and_recent_complete_transitions(self):
        p=copy.deepcopy(self.packet)
        for serial in range(20,32):
            stamp=p['at']
            seq=p['seq']+12
            p['ui_incidents']=(p['ui_incidents']+[dict(serial=serial,kind='survey_entity_only',
                in_battle=False,seq=seq,at=stamp+300.1)])[-8:]
            p['transitions']=(p['transitions']+[dict(kind=k,serial=serial,at=stamp+dt)
                for k,dt in [('shown',7),('end',299),('quit',300)]])[-12:]
            p.update(at=stamp+315,seq=seq+21,battle_serial=serial)
            for idx,record in enumerate(p['changes']):
                record.update(seq=seq+idx,at=stamp+300.1+idx)
            self.assertEqual(self.inspect(p)['phase'],'port_candidate',serial)
        self.assertEqual(len(p['ui_incidents']),8)
        for bad in (dict(ui_incidents=p['ui_incidents'][1:]),dict(transitions=p['transitions'][1:]),
                    dict(last_disconnect_seq=p['ui_incidents'][-2]['seq']+1)):
            self.assertEqual(self.inspect(dict(p,**bad))['reason'],'surveyData')
        for field,value in [('serial',6),('kind','survey_clear'),('seq',3),('in_battle',None)]:
            broken=copy.deepcopy(p)
            broken['ui_incidents'][2][field]=value
            self.assertEqual(self.inspect(broken)['reason'],'surveyData')
        p['transitions'][-5]['kind']='shown'
        self.assertEqual(self.inspect(p)['reason'],'surveyData')

    def test_fitting_a_new_ship_rolls_the_changes_but_not_the_proof(self):
        # Live 1.1.10: a ship bought and fitted with six modules after the
        # battle left only later changes, and the duty stopped in a clear port.
        p=copy.deepcopy(self.packet)
        p['changes']=[dict(copy.deepcopy(self.packet['changes'][-1]),seq=16334+i,at=190.+i) for i in range(8)]
        self.assertEqual(self.inspect(p)['phase'],'port_candidate')
        self.assertTrue(self.inspect(p)['closed_survey_retained'])
        self.assertFalse(known_survey(p))
        self.assertEqual(self.inspect(dict(p,at=198.,seq=16343))['reason'],'survey_settling')
        opened=dict(kind='survey_window',serial=19,in_battle=False,seq=16340,at=196.)
        for bad in (dict(changes=p['changes'][1:]),dict(ui_incidents=p['ui_incidents'][-1:]),
                    dict(ui_incidents=p['ui_incidents']+[opened]),dict(last_disconnect_seq=15610),
                    dict(battle_serial=20),dict(transitions=p['transitions'][-1:])):
            self.assertEqual(self.inspect(dict(p,**bad))['reason'],'surveyData',bad)
        for key,value in [('type','text'),('satisfaction_prompt',False),('answered',True)]:
            q=copy.deepcopy(p)
            q['changes'][3]['fields']['surveyData']['rows'][0][key]=value
            self.assertEqual(self.inspect(q)['reason'],'surveyData')
        p['changes'][-1]['fields']['windowManager']['rows'][0]['windows']['top']='InGameSurveyWindow'
        self.assertEqual(self.inspect(p)['reason'],'surveyData')

    def test_next_death_retains_entity_without_bypassing_respawn_or_enabling_requeue(self):
        q=copy.deepcopy(self.packet)
        q['transitions'].append(dict(kind='shown',serial=20,at=212.))
        q['ui_incidents'].append(dict(kind='survey_entity_only',serial=20,
            in_battle=True,seq=17665,at=256.))
        death=copy.deepcopy(q['changes'][-1]['fields'])
        death.update(battle=True,ended=False,own=dict(alive=False,respawn=0))
        death['windowManager']['rows'][0]['windows']={'top':'Battle','count':1}
        q.update(battle_serial=20,seq=17680,at=266.,in_battle=True,
                 changes=[dict(seq=17665,at=256.,fields=death)])
        def check(pkt,method=review_open_exit,returning=True):
            view=inspect_continuation(pkt,session=0.,now=pkt['at'],build='13699633')
            return method((pkt,view),serial=20,now=pkt['at'],build='13699633',returning=returning)
        self.assertTrue(check(q))
        self.assertFalse(check(q,returning=False))
        for own in (dict(alive=False,respawn=22),dict(alive=True,respawn=0),dict(alive=False)):
            bad=copy.deepcopy(q)
            bad['changes'][-1]['fields']['own']=own
            self.assertFalse(check(bad))
        self.assertFalse(check(dict(q,ui_incidents=q['ui_incidents'][-1:])))
        self.assertFalse(check(dict(q,last_disconnect_seq=16600)))
        prompt=copy.deepcopy(death)
        prompt['windowManager']['rows'][0]['windows']['top']='ConfirmExitBattleModalWindow'
        q['changes'].append(dict(seq=17670,at=260.,fields=prompt))
        self.assertTrue(check(q,review_terminal))
        self.assertFalse(check(q,review_terminal,returning=False))
        q['transitions'].append(dict(kind='quit',serial=20,at=262.))
        q.update(in_battle=False)
        for fields,expected in zip(self.packet['changes'][1:],('results','port_candidate')):
            packet=dict(q,changes=q['changes']+[dict(seq=17675,at=262.5,fields=fields['fields'])])
            self.assertEqual(self.inspect(packet)['phase'],expected)
        prompt['windowManager']['rows'][0]['windows']['top']='InGameSurveyWindow'
        self.assertEqual(self.inspect(packet)['reason'],'surveyData')
