import unittest
from copy import deepcopy
from tools.score_sandbox_motion import audit


def fixture():
    rows=[]
    for i in range(13):
        # 40x20 km rectangular map, a northward movement across the heading wrap.
        t=10+i*.5
        own=dict(id='me',parameter_id=11,team='own',alive=True,x=.25,y=1-(2+i*.05)/20,heading=(359+i)%360)
        board=dict(ships=[own],map=dict(name='map',width_km=40,height_km=20,metric_scale_known=True,
            coordinate_frame='normalized_minimap_top_left',metric_scale_source='owned_projection_affine_axes'))
        rows.append(dict(capture_id='case',source_frame=i,game_clock=t,sandbox=board,operations=[]))
    points=[dict(seconds=.25*j,x=10,north=2+.025*j,heading=(359+.5*j)%360) for j in range(21)]
    forecast=dict(source_frame=0,sent_game_clock=10.,controls=dict(telegraph=4,rudder=1),
        observed_controls=dict(telegraph=3,rudder=0),steps=[dict(axis='telegraph',value=4,sent_game_clock=10.),
        dict(axis='rudder',value=1,sent_game_clock=10.)],points=points)
    def receipt(key,clock,seq):
        return dict(kind='navigation_key',now_game=clock,observed_sequence=seq,input_inserted=True,key=key)
    rows[0]['operations']=[receipt('w',10.,0),dict(receipt('e',10.,0),sent_step_forecast=forecast)]
    rows[4]['operations']=[receipt('q',12.1,4)]
    return rows


class CompactMotionScore(unittest.TestCase):
    def test_exact_pair_not_double_counted_and_next_order_censors_long_windows(self):
        rows=fixture()
        result=audit([rows[0]]+rows)
        self.assertEqual(result['receipts'],3)
        self.assertEqual(result['unmatched_receipts'],1)
        self.assertEqual(result['by_axes'],{'rudder+telegraph':1})
        self.assertEqual(set(result['metrics']),{'1s','before_change'})
        self.assertAlmostEqual(result['metrics']['1s']['position_m']['max'],0.)
        self.assertAlmostEqual(result['metrics']['before_change']['heading_deg']['max'],0.)

    def test_clock_gap_and_marker_conflict(self):
        rows=fixture()
        self.assertEqual(audit(rows[:1]+rows[3:])['windows'],[])
        changed=deepcopy(rows[0]);changed['sandbox']['ships'][0]['x']=.5
        with self.assertRaisesRegex(ValueError,'conflicting pose'):audit([changed]+rows)
        changed['motion_observation']={'position_source':'map_marker'}
        rows[0]['motion_observation']={'position_source':'native_affine'}
        for frames in ([changed]+rows,[rows[0],changed]+rows[1:]):
            self.assertEqual(audit(frames)['metrics']['1s']['position_m']['median'],0.)

    def test_mismatched_identity_never_scores(self):
        rows=fixture();rows[4]['sandbox']['ships'][0]['id']='other'
        with self.assertRaisesRegex(ValueError,'mixed battle'):audit(rows)
        rows=fixture();rows[0]['operations'][0]['key']='s'
        with self.assertRaisesRegex(ValueError,'step does not match'):audit(rows)

