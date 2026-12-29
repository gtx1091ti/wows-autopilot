"""No native UI: the fake user32 only represents the original game HWND."""
import ctypes
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
from wows_autopilot.windows_input import Win32Backend,GUITHREADINFO
from wows_autopilot.combat_runtime import CombatRuntime


class GuestActivationTests(unittest.TestCase):
    def backend(self):
        b=object.__new__(Win32Backend)
        b.binding=NS(hwnd=21,pid=45)
        b.assert_target=Mock()
        b.user=Mock()
        b.user.GetForegroundWindow.return_value=21
        def thread(hwnd,pid):
            self.assertEqual(hwnd,21)
            pid._obj.value=45
            return 12
        b.user.GetWindowThreadProcessId.side_effect=thread
        def query(tid,ptr):
            self.assertEqual(tid,12)
            self.assertEqual(ptr._obj.cbSize,ctypes.sizeof(GUITHREADINFO))
            ptr._obj.hwndActive=21;ptr._obj.hwndFocus=21
            return True
        b.user.GetGUIThreadInfo.side_effect=query
        b.user.IsIconic.side_effect=[True,False]
        return b

    def test_only_bound_game_is_reactivated_and_no_controls_sent(self):
        b=self.backend()
        r=b.refresh_game_activation()
        self.assertTrue(r['before']['focus'])
        self.assertTrue(r['after']['active'])
        self.assertTrue(r['restored'])
        self.assertEqual([a.args for a in b.user.ShowWindowAsync.call_args_list],[(21,6),(21,9)])
        b.user.SendInput.assert_not_called()

    def test_menu_or_text_control_or_missing_focus_probe_never_cycles(self):
        for result in (dict(available=True,menu=True),dict(available=True,caret=True),dict(available=False)):
            b=self.backend();b.keyboard_focus=Mock(return_value=result)
            self.assertFalse(b.refresh_game_activation()['attempted'])
            b.user.ShowWindowAsync.assert_not_called()

    def test_two_missed_departure_steps_only_once_and_old_decision_revoked(self):
        guard=Mock(return_value=True)
        io=Mock();io.raw.backend.refresh_game_activation.return_value=dict(attempted=True)
        io.raw.operator_control=None
        c=NS(feedback=NS(departure_open=True,departure_misses=2))
        cam=dict(isAnimating=False,isTactical=False,observing=False,observedShipId=8)
        w=NS(sequence=15,speed_knots=0.,telegraph=0,jammed_axes=())
        order=dict(state='approach',navigation=dict(control=dict(telegraph=4)))
        rt=NS(controller=c,world=w,activation_guard=guard,_activation_tried=False,allow_navigation=True,
            frame=dict(own_ship=dict(status=dict(vehicle_id=8)),components={'global':{'camera':[dict(data=cam)]}}),
            training_gate=Mock(),decision=order,identity=('s',1,15),events=[],input_handoff=None,
            suspend_inputs=Mock(),_own_view=CombatRuntime._own_view)
        for attr,value in ((c.feedback,('departure_misses',1)),(w,('telegraph',1)),(w,('jammed_axes',('rudder',))),
                           (w,('speed_knots',3.)),(rt,('input_handoff',{'reason':'observing_camera'}))):
            key,changed=value;old=getattr(attr,key);setattr(attr,key,changed)
            self.assertFalse(CombatRuntime._restore_departure_focus(rt,io))
            setattr(attr,key,old)
        self.assertTrue(CombatRuntime._restore_departure_focus(rt,io))
        self.assertEqual(rt._discard_through_sequence,15)
        self.assertIsNone(rt.decision)
        rt.training_gate.discard_decision.assert_called_once()
        rt.decision=order
        self.assertFalse(CombatRuntime._restore_departure_focus(rt,io))
        io.raw.backend.refresh_game_activation.assert_called_once()

