"""Final return is disjoint from every continuation and queue path."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch

from tools import auto_task_daemon as daemon
from tools.leave_dead_battle import finish_in_port
from wows_autopilot.port_flow import PortFlow
from wows_autopilot.port_observation import inspect_continuation


class FinalPortTests(TestCase):
    def test_quota_completion_waits_for_a_positive_port_receipt(self):
        for completion in daemon.BATTLE_DONE:
            for ok in (True,False):
                with self.subTest(completion=completion,ok=ok), TemporaryDirectory() as d, \
                     patch.object(daemon,'STOP',Path(d)/'stop'),patch.object(daemon.threading,'Thread'), \
                     patch.object(daemon,'OperatorInput'),patch.object(daemon,'game_window',return_value=None):
                    owner=daemon.Daemon()
                    owner.note=Mock()
                    owner.session='s'
                    owner.start_task(dict(count=5),'test')
                    owner.task['completed']=4
                    owner.battle_key=('s',5)
                    state=dict(session='s',battle_seq=5,in_battle=completion=='own_ship_destroyed')
                    def reap(kind,record):
                        owner.child_kind=kind
                        owner.child=Mock(pid=201)
                        owner.child.poll.return_value=0
                        owner.child_log=Path(d)/'end.log'
                        owner.child_log.write_text(json.dumps(record),encoding='utf8')
                        owner.reap(state)
                    reap('take_over',dict(completion=completion))
                    self.assertTrue(owner.task['final_port'])
                    self.assertEqual(owner.task['completed'],5)
                    self.assertIsNone(owner.continuation)
                    with self.assertRaises(RuntimeError):owner.launch('next_battle')
                    owner.exit_origin=owner.battle_key
                    reap('final_port',dict(verified_port=True,battle_serial=5 if ok else 4,queue_clicks=0))
                    self.assertIsNone(owner.task)
                    self.assertIsNone(owner.continuation)
                    self.assertIn('已返回港口' if ok else '未能确认回港',owner.result)

    def test_final_command_cannot_request_again(self):
        with TemporaryDirectory() as d,patch.object(daemon,'STOP',Path(d)/'stop'), \
             patch.object(daemon,'WORK',Path(d)),patch.object(daemon.threading,'Thread'), \
             patch.object(daemon,'OperatorInput'),patch.object(daemon.subprocess,'Popen') as popen:
            owner=daemon.Daemon()
            owner.note=Mock()
            owner.start_task(dict(count=5),'test')
            owner.battle_key=('test-session',5)
            owner.task.update(final_port=True,completed=5)
            owner.launch('final_port')
            args=popen.call_args.args[0]
            self.assertEqual(args[-2:],['--final-port','5'])
            self.assertNotIn('--auto-queue',args)
            self.assertNotIn('--results-only',args)
            self.assertEqual(popen.call_args.kwargs['env']['WOWS_FINAL_SESSION'],'test-session')

    def test_last_result_and_late_survey_require_stable_return(self):
        base=json.loads((Path(__file__).parent/'fixtures/port-results-13699633.json').read_bytes())
        result=next(c for c in base['changes'] if c['seq']==323)
        instant=result['at']+3
        snapshot=dict(base,changes=[result],seq=330,at=instant)
        state=(snapshot,inspect_continuation(snapshot,session=base['session'],now=instant,build='13699633'))
        for path in [('result','port'),('survey','result','port'),('result','port','survey','port'),('port',)]:
            with self.subTest(path=path):
                steps=list(path)
                clock=[instant]
                flow=Mock(build='13699633')
                points=[]
                def tick(_):
                    clock[0]+=.25
                    if len(steps)>1 and steps[0]=='port':steps.pop(0)
                def action(visual,**kwargs):
                    self.assertTrue(kwargs['return_only'])
                    self.assertFalse(kwargs['staged_return'])
                    if steps[0]=='port':return 'port_verified',None
                    if steps[0]=='survey':return visual('survey')
                    return visual('results')
                def click(point,before_press):
                    before_press()
                    points.append(point)
                    steps.pop(0)
                flow.observe.side_effect=action
                io=Mock()
                io.click.side_effect=click
                with patch('tools.queue_asymmetric_port.port_reader',return_value=lambda phase:('dismiss_survey',(100,150))), \
                     patch('tools.queue_asymmetric_port.time.sleep',side_effect=tick), \
                     patch('tools.queue_asymmetric_port.time.monotonic',side_effect=lambda:clock[0]):
                    receipt=finish_in_port(1,flow,io,Mock(),Mock(),lambda:state,Mock(),
                        lambda _:(960,1000),clock=lambda:clock[0],pause=tick)
                self.assertEqual(receipt,dict(verified_port=True,queue_clicks=0,battle_serial=1))
                self.assertEqual(points,[{'survey':(100,150),'result':(960,1000)}[step] for step in path if step!='port'])
                self.assertGreaterEqual(clock[0]-instant,2)
                io.key_pulse.assert_not_called()

    def test_wrong_serial_cannot_act(self):
        io=Mock()
        with self.assertRaisesRegex(RuntimeError,'battle changed'):
            finish_in_port(5,Mock(),io,Mock(),Mock(),lambda:({'battle_serial':6},{}),Mock(),Mock())
        io.click.assert_not_called()
        io.key_pulse.assert_not_called()
