"""Exercise the game-window input recovery without touching a real keyboard."""
from types import SimpleNamespace as NS
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from wows_autopilot.duty_ime import ENV,GameIME,ImeLease,State,recover_after_missed_input
from tests import test_guest_activation as activation


class InputMethodTests(TestCase):
    def setUp(self):
        self.lease=ImeLease.create()
        self.addCleanup(self.lease.close)
        self.open=State(21,45,13,0x08040804,100,1,True)
        self.closed=self.open._replace(opened=False,conversion=0)
        self.game=Mock()
        self.game.read.return_value=self.open
        self.game.set_open.return_value=self.closed
        self.binding=NS(hwnd=21,pid=45)

    def test_real_lease_across_worker_and_duty_end(self):
        with patch.dict(os.environ,{ENV:self.lease.name,'WOWS_AUTO_TASK':'1'}), \
             patch('wows_autopilot.duty_ime.GameIME',return_value=self.game):
            self.assertEqual(recover_after_missed_input(self.binding),'closed')
            self.assertEqual(recover_after_missed_input(self.binding),'already_checked')
        self.game.set_open.assert_called_once_with(self.open,False)
        self.game.read.return_value=self.closed
        self.game.set_open.return_value=self.open
        self.assertEqual(self.lease.restore((21,45),lambda *_:self.game),'restored')
        self.game.set_open.assert_called_with(self.closed,True)
        self.assertIsNone(self.lease.restore((21,45)))

    def test_not_owned_or_already_closed_does_not_switch(self):
        with patch.dict(os.environ,{ENV:self.lease.name,'WOWS_AUTO_TASK':'0'}):
            self.assertEqual(recover_after_missed_input(self.binding),'not_owned')
        for state in (None,self.closed,self.open._replace(conversion=0)):
            self.game.read.return_value=state
            self.lease.suspend(self.game)
        self.game.set_open.assert_not_called()

    def test_same_window_with_changed_context_is_preserved(self):
        for state in (None,self.open,self.closed._replace(tid=33),self.closed._replace(ime=101),
                      self.closed._replace(layout=1033),self.closed._replace(conversion=3)):
            with self.subTest(state=state):
                lease=ImeLease.create()
                self.addCleanup(lease.close)
                self.assertEqual(lease.suspend(self.game),'closed')
                changed=Mock()
                changed.read.return_value=state
                self.assertEqual(lease.restore((21,45),lambda *_:changed),'state_changed')
                changed.set_open.assert_not_called()

    def test_changed_process_and_failed_set_never_force_another_state(self):
        self.game.set_open.return_value=None
        self.assertEqual(self.lease.suspend(self.game),'unconfirmed')
        self.assertIsNone(self.lease.restore((21,45)))
        self.assertEqual(self.lease.suspend(self.game),'already_checked')
        self.game.set_open.assert_called_once_with(self.open,False)
        lease=ImeLease.create()
        self.addCleanup(lease.close)
        self.game.set_open.return_value=self.closed
        self.assertEqual(lease.suspend(self.game),'closed')
        self.assertEqual(lease.restore((21,98),self.fail),'owner_changed')

    def fake(self):
        api=object.__new__(GameIME)
        api.hwnd,api.pid=21,45
        api.foreground=Mock(return_value=21)
        def owner(hwnd,pid):
            pid._obj.value=45
            return 13
        def focus(tid,ptr):
            info=ptr._obj
            info.hwndActive=info.hwndFocus=21
            return True
        api.thread=Mock(side_effect=owner)
        api.gui=Mock(side_effect=focus)
        api.default=Mock(return_value=100)
        api.layout=Mock(return_value=self.open.layout)
        api.control=Mock(return_value=0)
        return api

    def test_foreground_and_ime_ownership_or_language_not_verified(self):
        for fn,val in (('foreground',9),('default',0),('default',21),('layout',0x409),
                       ('gui',False),('thread',0)):
            device=self.fake()
            setattr(device,fn,Mock(return_value=val))
            self.assertIsNone(device.read())
            device.control.assert_not_called()
        bad=self.fake()
        def other_thread(hwnd,pid):
            pid._obj.value=45
            return 13 if hwnd==21 else 25
        bad.thread.side_effect=other_thread
        self.assertIsNone(bad.read())
        bad.control.assert_not_called()

    def test_checked_exchange_only_addresses_ime_and_confirms_the_result(self):
        dev=self.fake()
        self.assertIsNone(dev.read())  # hung receiver
        current=True
        def receive(hwnd,msg,op,val,flags,timeout,result):
            nonlocal current
            self.assertEqual((hwnd,msg),(100,0x283))
            self.assertLessEqual(timeout,100)
            if op==6:current=bool(val)
            result._obj.value=int(current)
            return 1
        dev.control.side_effect=receive
        self.assertEqual(dev.read(),self.open)
        self.assertEqual(dev.set_open(self.open,False),self.closed)
        self.assertIsNone(dev.set_open(self.open,False))
        self.assertEqual(dev.set_open(self.closed,True),self.open)
        self.assertEqual([q.args[3]for q in dev.control.call_args_list if q.args[2]==6],[0,1])

    def test_recovered_input_method_does_not_minimize_or_type(self):
        backend=activation.GuestActivationTests().backend()
        with patch('wows_autopilot.duty_ime.recover_after_missed_input',return_value='closed'):
            self.assertEqual(backend.refresh_game_activation()['ime'],'closed')
        backend.user.ShowWindowAsync.assert_not_called()
        backend.user.SendInput.assert_not_called()

    def test_port_ime_reopens_in_english_then_restores_the_original_mode(self):
        # Measured on the 13699633 Chinese client, inside the empty search
        # field. The port's non-text context must never be activated for it.
        dev=self.fake()
        initial=self.open._replace(conversion=1025)
        english=initial._replace(conversion=0)
        state=initial
        reads=0
        def exchange(hwnd,msg,op,val,flags,timeout,result):
            nonlocal state,reads
            if op==6:
                self.assertEqual(val,0)
                state=state._replace(opened=False)
            elif op==2:
                self.assertEqual(val,1025)
                state=state._replace(conversion=val)
            elif op==5:
                result._obj.value=state.opened
            elif op==1:
                result._obj.value=state.conversion
                if not state.opened:
                    reads+=1
                    state=english
            else:self.fail('unexpected IME command')
            return 1
        dev.control.side_effect=exchange
        with patch('wows_autopilot.duty_ime.time.sleep'):
            self.assertEqual(self.lease.suspend(dev),'closed')
        self.assertEqual(reads,1)
        self.assertEqual(dev.read(),english)
        self.assertEqual(self.lease.restore((21,45),lambda *_:dev),'restored')
        self.assertEqual(dev.read(),initial)
        self.assertEqual([(q.args[2],q.args[3])for q in dev.control.call_args_list
                         if q.args[2] in (2,6)],[(6,0),(2,1025)])

    def test_converted_mode_is_never_written_into_a_new_or_inactive_context(self):
        for state in (self.closed,self.open,self.open._replace(ime=112,conversion=0)):
            dev=self.fake()
            dev.read=Mock(return_value=state)
            self.assertFalse(dev.restore_conversion(self.open._replace(conversion=0),1025))
            dev.control.assert_not_called()
