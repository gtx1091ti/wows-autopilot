"""Offline, public-API mocks only."""
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock
from diagnostics.review_marker_receipts import review


class Entity(dict):
    def __init__(self, ident, **data):
        super().__init__(data)
        self.id=ident


class ReceiptJoinTests(unittest.TestCase):
    def setUp(self):
        self.clicked=dict(kind='secondary_lock',input_inserted=True,observed_sequence=10,
                          secondary_target_id=5,now_game=19.,cursor_at_point=True)
        self.ack=dict(kind='secondary_marker_receipt',confirmed=True,source_frame=11,target_id=5)
        self.active=dict(t=18.92,active=True,ui={'selectedMouseHandler':[5],'nearest':[
            dict(id=5,dx=1,dy=-25,centered=False,radius=45)]})
        self.summary=dict(schema=1,clock='game_seconds',state='finished',read_only=True,
                          rows=[self.active,dict(t=19.,active=False)])

    def rows(self,*ops):
        return review([dict(operations=ops)],self.summary)['attempts']

    def test_one_match_keeps_ack_separate_from_hover(self):
        row,=self.rows(self.clicked,self.clicked,dict(self.ack,confirmed=False))
        self.assertFalse(row['acknowledged'])
        self.assertEqual(row['selected_samples'],1)
        self.assertEqual(row['first_selected_ms'],-80)
        self.assertEqual(row['offsets'][0]['dy'],-25)
        self.assertTrue(row['os_cursor'])

    def test_one_episode_cannot_supply_two_clicks(self):
        a,b=self.rows(self.clicked,dict(self.clicked,observed_sequence=11,now_game=19.1))
        self.assertEqual((a['match'],b['match']),('ambiguous','ambiguous'))
        self.assertNotIn('selected_samples',a)

    def test_prior_handler_without_matching_cursor_does_not_establish_aligned_hover(self):
        ui=dict(self.active['ui'],over_gui=False,geometry='observed')
        self.summary['rows']=[
            dict(t=18.86,active=True,ui=dict(ui,nearest=[dict(id=5,dx=30,dy=-25)])),
            dict(t=18.90,active=True,ui=dict(ui,selectedMouseHandler=[])),
            dict(t=18.93,active=True,ui=dict(ui,over_gui=True)),
            dict(t=18.97,active=True,ui=ui)]
        row,=self.rows(self.clicked,self.ack)
        self.assertEqual(row['first_selected_ms'],-140.)
        self.assertEqual(row['first_aligned_hover_ms'],-30.)

    def test_late_hover_is_not_proof_of_receipt(self):
        for t, ids, expected in ((18.95, [5], 'before_tail'), (18.99, [5], 'in_tail'),
                                 (19.01, [5], 'after_end'), (18.97, [], 'not_observed'),
                                 (18.97, None, 'unknown')):
            with self.subTest(t=t, ids=ids):
                self.summary['rows'] = [dict(t=t, active=True, ui=dict(selectedMouseHandler=ids))]
                row, = self.rows(self.clicked)
                self.assertEqual(row['first_hover'], expected)
                self.assertIsNone(row['acknowledged'])

    def test_receipt_after_retry_in_compact_frame_matches_earlier_input(self):
        retry = dict(self.clicked, observed_sequence=11, now_game=20.)
        first, second = self.rows(self.clicked, retry, dict(self.ack, confirmed=False),
                                  dict(self.ack, source_frame=12))
        self.assertIs(first['acknowledged'], False)
        self.assertIs(second['acknowledged'], True)
        self.assertEqual(second['receipt_frame'], 12)

    def test_conflicting_receipts_and_partial_observations_are_unknown(self):
        self.summary['rows'] = [dict(t=18.94, active=True, ui=dict(selectedMouseHandler=[])),
                                dict(t=18.95, active=True, ui={})]
        row, = self.rows(self.clicked, self.ack, dict(self.ack, confirmed=False))
        self.assertEqual(row['first_hover'], 'unknown')
        self.assertIsNone(row['acknowledged'])

    def test_client_is_bound_to_click_not_later_receipt_and_old_recordings_count_missing(self):
        events = [
            dict(kind='viewport_mapping_verified', source_frame=9, client_width_px=1600, client_height_px=900),
            self.clicked, dict(kind='viewport_suspended', source_frame=11),
            dict(self.clicked, observed_sequence=11, now_game=20., cursor_at_point=None),
            dict(kind='viewport_rebound', source_frame=12, width=1280, height=960),
            self.ack, dict(self.clicked, observed_sequence=13, now_game=21.)]
        result = review([dict(operations=events)])
        groups = result['by_client']
        self.assertEqual(groups['1600x900']['confirmed'], 1)
        self.assertEqual(groups['unknown']['cursor_unknown'], 1)
        self.assertEqual(groups['1280x960']['missing'], 1)
        self.assertEqual(groups['1280x960']['unconfirmed'], 0)
        self.assertEqual(result['attempts'][0]['match'], 'missing')

    def test_bad_clock_rejected_and_missing_data_not_counted_as_negative(self):
        row,=self.rows(dict(self.clicked,now_game=50),dict(self.ack,source_frame=30))
        self.assertEqual(row['match'],'missing')
        self.assertIsNone(row['acknowledged'])
        self.summary['rows'].reverse()
        with self.assertRaises(ValueError):self.rows(self.clicked)

    def test_read_diagnostics_are_not_receipts(self):
        row,=self.rows(dict(self.clicked,hover_reread='empty',hover_unavailable_reason='context'))
        self.assertEqual((row['hover_reread'],row['hover_unavailable_reason']),('empty','context'))
        self.assertIsNone(row['acknowledged'])

    def test_port_reservation_is_independent_of_click_and_hover_feedback(self):
        reservation=dict(kind='port_queue_reservation', detector='solo_header', ocr_loaded=False)
        clicked=dict(self.clicked, hover_state='selected', hover_reads=3, requested_hold_ms=40, hold_ms=55.1)
        def audit(*ops):
            return review([dict(operations=ops)])
        data=audit(reservation,clicked,reservation)
        self.assertEqual(data['port_queue_reservation'],dict(detector='solo_header',ocr_loaded=False))
        row,=data['attempts']
        self.assertEqual((row['hover_state'],row['hold_ms']),('selected',55.1))
        self.assertIsNone(row['acknowledged'])
        self.assertIsNone(audit(clicked)['port_queue_reservation'])
        self.assertIsNone(audit(reservation,dict(reservation,ocr_loaded=True))['port_queue_reservation'])
        self.assertIsNone(audit(dict(reservation,ocr_loaded=0))['port_queue_reservation'])


class MarkerReviewTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.summary=self.root/'marker-summary.json'
        self.t=0.
        self.mouse=NS(x=300,y=175,active=False,overGUI=False)
        self.groups={'mouse':[Entity(1,mouse=self.mouse)],
                     'stage':[Entity(1,stage=NS(width=1920,height=1080))],
                     'screenPosition':[], 'selectedMouseHandler':[],'closestMouseHandler':[]}
        self.cc=NS(mouse='mouse',stage='stage',mouseHandler='mouseHandler',screenPosition='screenPosition')
        self.events=Mock(spec=['onBattleShown','onBattleQuit','onBattleEnd'])
        self.callbacks=Mock(spec=['perTick','cancel'])
        self.battle=Mock(spec=['getAllShips'])
        self.battle.getAllShips.return_value=[NS(uiId=5,isAlive=lambda:True),NS(uiId=6,isAlive=lambda:False)]

    def load(self):
        data=runpy.run_path(str(Path(__file__).resolve().parents[1]/'diagnostics/MarkerReview/Main.py'),
            init_globals=dict(long=int,events=self.events,callbacks=self.callbacks,battle=self.battle,
                constants=NS(UiComponents=self.cc),dataHub=NS(getEntityCollections=self.groups.get),
                utils=NS(getModDir=lambda:str(self.root),isFile=lambda p:Path(p).is_file(),
                    jsonEncode=json.dumps,getTimeFromGameStart=lambda:self.t)))
        return data['instance']

    def start(self):
        (self.root/'enabled').touch()
        a=self.load()
        a.enter()
        a.enter()
        self.callbacks.perTick.assert_called_once()
        return a

    def test_disabled_or_existing_receipt_does_not_subscribe(self):
        self.load()
        self.assertFalse(self.summary.exists())
        (self.root/'enabled').touch()
        self.summary.write_text('previous')
        self.load()
        self.assertEqual(self.summary.read_text(),'previous')
        self.events.onBattleShown.assert_not_called()

    def test_opt_in_live_output_clears_when_mouse_deactivates(self):
        token='a'*32
        (self.root/'live-id').write_text(token)
        a=self.start()
        path=self.root/'marker-live.json'
        initial=json.loads(path.read_bytes())
        self.assertIsNone(initial['ui'])
        self.assertEqual(initial['run'],token)
        self.mouse.active=True
        self.t=20.
        a.tick()
        current=json.loads(path.read_bytes())
        self.assertEqual(current['start'],20)
        self.assertEqual(current['ui']['stage'],[1920,1080])
        self.assertGreater(current['seq'],initial['seq'])
        self.t+=.02
        self.mouse.active=False
        a.tick()
        self.assertIsNone(json.loads(path.read_bytes())['ui'])
        a.finish()
        self.assertIsNone(json.loads(path.read_bytes())['t'])

    def test_no_live_output_without_opt_in_id(self):
        a=self.start()
        self.mouse.active=True
        a.tick()
        a.finish()
        self.assertFalse((self.root/'marker-live.json').exists())

    def test_only_relative_marker_observations_of_visible_live_ships(self):
        a=self.start()
        for ident in (5,6,7):
            ship=Entity(ident,mouseHandler=NS(markerSize=32,isCentered=False),
                       screenPosition=NS(position=NS(x=300,y=200),extended=False,behindCamera=False))
            self.groups['screenPosition'].append(ship)
            self.groups['selectedMouseHandler'].append(ship)
        a.tick()
        self.battle.getAllShips.assert_not_called()
        self.mouse.active=True
        self.t=.05
        a.tick()
        self.t=.6
        a.tick()
        self.battle.getAllShips.assert_called_once()
        self.mouse.active=False
        self.t=.7
        a.tick()
        self.assertEqual(json.loads(self.summary.read_bytes())['state'],'ready')
        a.finish()
        a.enter()
        a.finish()
        self.callbacks.cancel.assert_called_once()
        self.callbacks.perTick.assert_called_once()
        report=json.loads(self.summary.read_bytes())
        self.assertEqual(report['state'],'finished')
        self.assertEqual(len(report['rows']),2)
        ui=report['rows'][0]['ui']
        self.assertEqual(ui['selectedMouseHandler'],[5])
        self.assertEqual(ui['closestMouseHandler'],[])
        self.assertIsNone(ui['lookMouseHandler'])
        self.assertEqual(ui['nearest'],[dict(id=5,dx=0,dy=-25,radius=32,centered=False)])
        self.assertNotIn('300',json.dumps(report['rows']))

    def test_ambiguous_mouse_is_unavailable_not_idle(self):
        a=self.start()
        self.groups['mouse']*=2
        a.tick()
        self.assertEqual(a.counters['unavailable'],1)
        self.assertEqual(a.counters['idle'],0)
        self.battle.getAllShips.assert_not_called()
        self.t=1801.
        a.tick()
        self.assertFalse(a.active)

    def test_bounded_buffer_and_no_unbounded_active_loop(self):
        a=self.start()
        for i in range(900):
            self.t=i*.02
            self.mouse.active=bool(i%2)
            a.tick()
        self.assertFalse(a.active)
        self.assertEqual(len(json.loads(self.summary.read_bytes())['rows']),768)

    def test_failures_stop_after_five_and_never_record_exception_content(self):
        a=self.start()
        self.mouse.active=True
        self.battle.getAllShips.side_effect=ValueError('sensitive')
        for i in range(10):
            self.t=float(i)
            a.tick()
            self.mouse.active=False
            self.t+=.5
            a.tick()
            self.mouse.active=True
        self.assertNotIn('sensitive',self.summary.read_text())
        self.assertEqual(a.counters['errors'],5)
        self.assertFalse(a.active)
