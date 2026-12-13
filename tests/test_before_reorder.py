import unittest
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from tools.score_published_helm_forecasts import before_reorder,audit,heading_evidence,pose_errors


class BeforeReorderTests(unittest.TestCase):
    def test_initial_offset_is_not_turn_error_across_north(self):
        r=pose_errors(dict(heading=359,x=2,north=3),(2.001,3.002,2),
                      (0,0,0),(0,0,3))
        self.assertAlmostEqual(r['forward_error_m'],2)
        self.assertAlmostEqual(r['right_error_m'],1)
        self.assertEqual(r['initial_heading_offset_deg'],-1)
        self.assertEqual(r['turn_error_deg'],0)

    def test_heading_evidence_uses_only_past_for_source_and_skips_gaps(self):
        times=[1,1.5,2,4]
        poses=[(0,0,h) for h in (89,90,90,90)]
        self.assertFalse(heading_evidence(times,poses,1.9,2)['source_heading_repeated'])
        self.assertEqual(heading_evidence(times,poses,2,3),
                         dict(source_heading_repeated=True,end_heading_repeated=False))

    def setUp(self):
        self.forecast=dict(sent_game_clock=10.,source_frame=7,points=[
            dict(seconds=i*.25,x=i*.025,north=0.,heading=(359+i)%360) for i in range(21)])

    def test_subsecond_update_only_uses_pose_before_input(self):
        result=before_reorder(self.forecast,10.7,[10.,10.375,10.7],
                              [(1.,1.,359.),(1.0375,1.,.5),(2.,2.,90.)])
        self.assertAlmostEqual(result['h'],.375)
        self.assertAlmostEqual(result['displacement_error_m'],0.)
        self.assertAlmostEqual(result['heading_error_deg'],0.)

    def test_no_observed_motion_before_new_order(self):
        self.assertIsNone(before_reorder(self.forecast,10.1,[10.,10.5],[(0,0,0),(1,0,0)]))

    def test_archived_pair_scores_only_until_next_input_and_rejects_misbound_step(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            forecast=dict(self.forecast,observed_controls={'telegraph':2,'rudder':0},controls={'telegraph':3,'rudder':1},
                          steps=[dict(axis='telegraph',value=3,sent_game_clock=9.99),dict(axis='rudder',value=1,sent_game_clock=10.)])
            events=[dict(kind='map_projection_calibration_verified',calibration=dict(verified=True,
                    capture_id=folder.name,context=['fixture',1],own_ui_id=11,native_unit_km=.03))]
            for seq,key,t in [(7,'w',9.99),(7,'e',10.),(8,'q',12.1)]:
                receipt=dict(kind='navigation_key',input_inserted=True,observed_sequence=seq,key=key,now_game=t)
                if key=='e':receipt['sent_step_forecast']=forecast
                events.append(dict(kind='scoped_input',receipt=receipt))
            frames=[]
            for p in forecast['points']:
                frames.append(dict(session='fixture',battle_serial=1,game_clock=10+p['seconds'],
                    own_ship=dict(uiId=11,alive=True,position={'x':p['x']/.03,'z':0}),
                    components={'visible_entities':{'11':{'mapPosition':{'yaw':math.radians(p['heading'])}}}}))
            def write(file,rows):
                (folder/file).write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf8')
            write('director-frames.jsonl',frames)
            write('director-training.jsonl',events)
            result=audit(folder)
            self.assertEqual(result['published'],1)
            self.assertEqual([r['h'] for r in result['windows']],[1])
            self.assertAlmostEqual(result['windows'][0]['displacement_error_m'],0)
            self.assertEqual(result['before_next_input'][0]['h'],2)
            events[1]['receipt']['key']='s'
            write('director-training.jsonl',events)
            with self.assertRaisesRegex(ValueError,'step does not match'):audit(folder)
