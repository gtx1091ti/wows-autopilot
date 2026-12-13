import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock,patch
from PIL import Image
from tools.queue_asymmetric_port import classify,process_port


class PortHoverTests(unittest.TestCase):
    def test_hidden_ship_prompts_hover_clear_only(self):
        def response(text,x=486):
            return ([[x,38]]*4,text,.99)
        top=[response('加入战斗'),response('非对称战斗',720)]
        im=Image.new('RGB',(1920,1080))
        engine=Mock(side_effect=[(top,None),([response('银币')],None),([],None)])
        self.assertEqual(classify(im,engine),('clear_hover',(960,464)))
        engine=Mock(side_effect=[(top,None),([response('X施里芬')],None)])
        self.assertEqual(classify(im,engine)[0],'queue')
        engine=Mock(side_effect=[([top[0]],None),([response('X施里芬')],None),([],None)])
        self.assertEqual(classify(im,engine),('unknown',None))

    def test_only_one_move_then_two_fresh_complete_identifications(self):
        with tempfile.TemporaryDirectory() as d,patch('tools.queue_asymmetric_port.time.sleep'):
            receipt=Path(d)/'attempt.json'
            hover=('clear_hover',(960,464));queue=('queue',(960,30))
            io=Mock();backend=Mock();check=Mock()
            observer=Mock(side_effect=[hover]*5+[queue,('unknown',None),queue,queue])
            process_port('id',receipt,io,backend,check,observer)
            self.assertEqual(observer.call_count,9)
            backend.send.assert_called_once_with('move_absolute',960,464)
            io.click.assert_called_once_with((960,30),before_press=check)
            self.assertTrue(receipt.exists())
            io.release_all.assert_called_once()

    def test_results_bottom_button_requires_report_and_unambiguous_label(self):
        im=Image.new('RGB',(1920,1080))
        def item(t,x,y):return ([[x,y]]*4,t,.99)
        report=[item('战斗开始时间：12.12.2026 18:27',650,136)]
        port=item('回到港口',768,900)
        other=item('再次战斗',1010,900)
        def classify_panel(title,buttons):
            engine=Mock(side_effect=[([],None),([],None),([],None),(title,None),(buttons,None)])
            return classify(im,engine)
        self.assertEqual(classify_panel(report,[other,port]),('return',(960,945)))
        self.assertEqual(classify_panel([],[port]),('unknown',None))
        self.assertEqual(classify_panel(report,[port,port]),('unknown',None))
        self.assertEqual(classify_panel(report,[other]),('unknown',None))

    def test_return_only_never_presses_battle(self):
        with patch('tools.queue_asymmetric_port.time.sleep'):
            for start_in_port in (False,True):
                io=Mock();check=Mock()
                states=[] if start_in_port else [('return',(80,50))]*2
                observer=Mock(side_effect=states+[('queue',(960,30))]*2)
                process_port(None,None,io,Mock(),check,observer,return_only=True)
                if start_in_port:io.click.assert_not_called()
                else:io.click.assert_called_once_with((80,50),before_press=check)
                io.release_all.assert_called_once()

    def test_never_click_if_name_stays_hidden(self):
        with tempfile.TemporaryDirectory() as d,patch('tools.queue_asymmetric_port.time.sleep'):
            io=Mock();backend=Mock();check=Mock()
            receipt=Path(d)/'attempt.json'
            observer=Mock(side_effect=[('clear_hover',(960,464))]*5+[TimeoutError()])
            with self.assertRaises(TimeoutError):process_port('id',receipt,io,backend,check,observer)
            io.click.assert_not_called()
            self.assertFalse(receipt.exists())
            backend.send.assert_called_once()

