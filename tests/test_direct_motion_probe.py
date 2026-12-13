import tempfile,unittest
from types import SimpleNamespace as NS
import test_telemetry_probe as probe_tests

class DirectMotionProbeTests(unittest.TestCase):
    def test_schema_named_fields_are_read_without_assuming_units_or_calling_methods(self):
        def not_a_scalar():raise AssertionError('schema scalar must not invoke a callable')
        ship=NS(serverSpeedRaw=100,enginePower=0,engineDir=-1,ruddersAngle=.52359879,
                isOnForsage=False,maxServerSpeedRaw=not_a_scalar)
        with tempfile.TemporaryDirectory() as directory:
            scope=probe_tests.TelemetryProbeTests().load(directory)
            result=scope['inspect_motion_interface'](ship);values=result['values']
            self.assertEqual(values['serverSpeedRaw']['value'],100)
            self.assertFalse(values['serverSpeedRaw']['unit_verified'])
            self.assertEqual(values['enginePower']['value'],0)
            self.assertEqual(values['isOnForsage']['value'],False)
            self.assertEqual(values['speedSignDir']['state'],'not_exposed')
            self.assertEqual(values['maxServerSpeedRaw']['state'],'unexpected_callable_not_invoked')
            self.assertIn('enginePower',result['public_motion_member_names'])

    def test_old_survey_reports_schema_fields_as_untested_not_unavailable(self):
        from tools.summarize_direct_motion import summarize
        frame={'own_ship':{'uiId':1,'teamId':0},'visible_ships':[{'uiId':2,'teamId':1,
            'direct_motion_probe':{'state':'sampled','values':{'getVelocity':{'state':'not_exposed'}}}}]}
        result=summarize([frame])
        self.assertIn('serverSpeedRaw',result['replicated_fields_not_tested_on_any_enemy_interface'])
        self.assertEqual(result['enemy_direct_value_candidates']['encoded_speed'],[])
    def test_zero_none_missing_and_failed_getters_remain_distinct_and_sampling_is_bounded(self):
        calls=[]
        def velocity():calls.append('velocity');return NS(x=1.,y=0.,z=2.)
        def unavailable():raise RuntimeError('unavailable for this ship')
        def forbidden_setter():raise AssertionError('must not call setters')
        ship=NS(uiId=7,speed=0.,getSpeed=lambda:None,getVelocity=velocity,getAcceleration=unavailable,
            setSpeed=forbidden_setter,_hiddenVelocity=99)
        with tempfile.TemporaryDirectory() as directory:
            scope=probe_tests.TelemetryProbeTests().load(directory);clock=[100.]
            scope['utils'].getTimeFromGameStart=lambda:clock[0]
            result=scope['inspect_ship_motion'](ship);values=result['values']
            self.assertEqual(values['speed']['value'],0.)
            self.assertEqual(values['getSpeed']['state'],'returned_none')
            self.assertEqual(values['getYawRate']['state'],'not_exposed')
            self.assertEqual(values['getAcceleration']['state'],'read_failed')
            self.assertEqual(values['getVelocity']['value'],{'x':1.,'y':0.,'z':2.})
            self.assertNotIn('_hiddenVelocity',result['public_motion_member_names'])
            self.assertNotIn('setSpeed',values)
            scope['inspect_ship_motion'](ship);self.assertEqual(len(calls),1)
            for i in range(1,25):clock[0]=100+i*2.;scope['inspect_ship_motion'](ship)
            self.assertEqual(len(calls),12)
            self.assertEqual(scope['inspect_ship_motion'](ship)['state'],'not_due_or_budget_complete')
