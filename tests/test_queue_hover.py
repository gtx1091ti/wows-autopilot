import tempfile
from pathlib import Path
import unittest
from tests.menu_transport import deliver_menu_press
from unittest.mock import ANY,Mock,patch
from PIL import Image
from tools.queue_asymmetric_port import classify,process_port


class PortHoverTests(unittest.TestCase):
    def test_port_ultrawide_offset(self):
        image=Image.new('RGB',(3440,1440))
        image.paste('gray',(440,0,3000,1440))
        def row(t,x,y):return ([[x,y]]*4,t,.99)
        engine=Mock(side_effect=[([row('加入战斗',487,40),row('非对称战斗',734,28)],None),
                                 ([row('X施里芬',274,66)],None),([],None)])
        review={}
        self.assertEqual(classify(image,engine,review=review),('queue',(1720,40)))
        self.assertEqual((review['left_pad'],review['right_pad']),(440,440))

    def test_paired_black_bands_only_and_physical_button_offset(self):
        from tools.queue_asymmetric_port import port_letterbox
        frame=Image.new('RGB',(2880,1800))
        self.assertEqual(port_letterbox(frame),(0,0))
        frame.paste('gray',(0,90,2880,1710))
        self.assertEqual(port_letterbox(frame),(90,90))
        def row(text,x,y):return ([[x,y]]*4,text,.99)
        bar=[row('加入战斗',487,40),row('非对称战斗',734,28)]
        engine=Mock(side_effect=[(bar,None),([row('X施里芬',274,66)],None),([],None)])
        self.assertEqual(classify(frame,engine),('queue',(1440,135)))
        frame.paste('gray',(0,1710,2880,1800))
        self.assertEqual(port_letterbox(frame),(0,0))
        frame.paste('black',(0,1710,2880,1800))
        frame.paste('white',(0,0,30,30))
        self.assertEqual(port_letterbox(frame),(0,0))
        self.assertEqual(port_letterbox(Image.new('RGB',(2880,1800),'gray')),(0,0))

    def test_unknown_records_missing_and_rejected_fields_without_ocr_text(self):
        def item(t,x,y,score=.98):
            return ([[x,y]]*4,t,score*len(t)/(len(t)+1))
        bar=[item('加入战斗',487,40),item('非对称战斗',730,28,.893)]
        ships=[item('X施里芬',274,66),item('private-player-123',120,22)]
        header=[item('加入战斗',100,40),item('非对称战斗',1450,28)]
        engine=Mock(side_effect=[(r,None) for r in (bar,ships,[],header)])
        review={'old':True}
        result=classify(Image.new('RGB',(2880,1800)),engine,review=review)
        self.assertEqual(result,('unknown',None))
        self.assertEqual(review['regions'][0]['scores']['mode'],.893)
        self.assertEqual(review['regions'][-1]['scores']['button'],.98)
        self.assertEqual(review['header_buttons'],0)
        self.assertTrue(review['local_ship'])
        self.assertFalse(review['local_mode'])
        self.assertNotIn('old',review)
        self.assertNotIn('private-player',str(review))

    def test_hidden_ship_prompts_hover_clear_only(self):
        def response(text,x=486):
            return ([[x,38]]*4,text,.99)
        top=[response('加入战斗'),response('非对称战斗',720)]
        im=Image.new('RGB',(1920,1080))
        engine=Mock(side_effect=[(top,None),([response('银币')],None),([],None),([],None),([],None)])
        self.assertEqual(classify(im,engine),('clear_hover',(960,464)))
        engine=Mock(side_effect=[(top,None),([response('X施里芬')],None),([],None)])
        self.assertEqual(classify(im,engine)[0],'queue')
        engine=Mock(side_effect=[([top[0]],None),([response('X施里芬')],None),([],None),([],None)])
        self.assertEqual(classify(im,engine),('unknown',None))

    def test_900p_full_header_rechecks_without_lowering_score_floor(self):
        def row(t,x,y,score=.99):
            return ([[x,y]]*4,t,score*len(t)/(len(t)+1))
        im=Image.new('RGB',(1600,900))
        narrow=[row('加入战斗',487,40),row('非对称战斗',734,28,.893)]
        ship=row('X施里芬',274,66)
        button=row('加入战斗',1280,40,.93)
        mode=row('非对称战斗',1528,28,.96)
        name=row('X施里芬',2219,152)
        complete=[button,mode,name]
        def check(top,bar=narrow):
            engine=Mock(side_effect=[(bar,None),([ship],None),([],None),(top,None)])
            return classify(im,engine)
        self.assertEqual(check(complete),('queue',(800,25)))
        self.assertEqual(check(complete+[row('版本导航仪',71,154)]),('queue',(800,25)))
        self.assertEqual(check(complete,[]),('queue',(800,25)))
        for invalid in ([button,mode],[name,mode],[button,name],
                        [button,name,row('非对称战斗',1528,28,.893)],
                        [button,name,row('非对称战斗',1528,250)],
                        [mode,name,row('加入战斗',1330,40)],
                        complete+[button],complete+[row('个人成绩',300,230)],
                        complete+[row('版本导航仪',1250,154)],complete+[row('关闭',2440,58)]):
            self.assertEqual(check(invalid),('unknown',None))
        self.assertEqual(check(complete,narrow+[row('随机战斗',734,28)]),('unknown',None))

    def test_only_one_move_then_two_fresh_complete_identifications(self):
        with tempfile.TemporaryDirectory() as d,patch('tools.queue_asymmetric_port.time.sleep'):
            receipt=Path(d)/'attempt.json'
            hover=('clear_hover',(960,464));queue=('queue',(960,30))
            io=Mock();backend=Mock();check=Mock()
            observer=Mock(side_effect=[hover]*5+[queue,('unknown',None),queue,queue])
            io.click.side_effect=deliver_menu_press
            process_port('id',receipt,io,backend,check,observer)
            self.assertEqual(observer.call_count,9)
            backend.send.assert_called_once_with('move_absolute',960,464)
            io.click.assert_called_once_with((960,30),before_press=check,reserve_press=ANY)
            self.assertTrue(receipt.exists())
            io.release_all.assert_called_once()

    def test_results_bottom_button_requires_report_and_unambiguous_label(self):
        im=Image.new('RGB',(1920,1080))
        def item(t,x,y):return ([[x,y]]*4,t,.99)
        report=[item('战斗开始时间：12.12.2026 18:27',650,136)]
        port=item('回到港口',768,900)
        other=item('再次战斗',1010,900)
        def classify_panel(title,buttons):
            engine=Mock(side_effect=[([],None),([],None),([],None),(buttons,None),(title,None)])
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


    def test_post_battle_survey_only_dismisses_the_unambiguous_dialog(self):
        im=Image.new('RGB',(1920,1080))
        def row(t,y):return ([[768,y]]*4,t,.99)
        q=row('您对刚刚进行的这场战斗满意度如何？',140)
        close=row('关闭',600)
        for lines,expected in (([q,close],'dismiss_survey'),([close],'unknown'),
                               ([q,close,close],'unknown'),([q,row('提交',600)],'unknown')):
            engine=Mock(side_effect=[([],None)]*3+[(lines,None),([],None)])
            self.assertEqual(classify(im,engine)[0],expected)
        with patch('tools.queue_asymmetric_port.time.sleep'):
            io,check=Mock(),Mock()
            observed=Mock(side_effect=[('dismiss_survey',(100,200))]*4+[('return',(10,20))]*2+[('queue',(1,2))]*2)
            process_port(None,None,io,Mock(),check,observed,return_only=True)
            self.assertEqual([a.args[0] for a in io.click.call_args_list],[(100,200),(10,20)])

    def test_survey_overrides_port_bar_then_rechecks_mode_ship_and_queue(self):
        def row(t,x,y=38):return ([[x,y]]*4,t,.99)
        bar=[row('加入战斗',486),row('非对称战斗',720)]
        ship=[row('X施里芬',100)]
        panel=[row('您对刚刚进行的这场战斗满意度如何?',768,168),row('关闭',768,620)]
        im=Image.new('RGB',(1920,1080))
        for value in (panel,[]):
            engine=Mock(side_effect=[(bar,None),(ship,None),(value,None)])
            result=classify(im,engine)
            self.assertEqual(result[0],'dismiss_survey' if value else 'queue')
        with tempfile.TemporaryDirectory() as d, patch('tools.queue_asymmetric_port.time.sleep'):
            path=Path(d)/'attempt.json'
            observer=Mock(side_effect=[('dismiss_survey',(960,735))]*2+[('queue',(960,30))]*2)
            io,check=Mock(),Mock()
            io.click.side_effect=deliver_menu_press
            process_port('id',path,io,Mock(),check,observer)
            self.assertEqual([c.args[0] for c in io.click.call_args_list],[(960,735),(960,30)])
            self.assertTrue(path.is_file())

    def test_results_survey_never_uses_a_rating_or_a_stale_button(self):
        from wows_autopilot.post_battle_survey import SurveyDismissal
        q=('您对刚刚进行的这场战斗满意度如何？',(300,90))
        first=[q,('非常满意',(200,200)),('关闭',(300,400))]
        behind=[('继续战斗！',(600,500))]
        click,guard=Mock(),Mock()
        with patch('wows_autopilot.post_battle_survey.time.sleep'):
            handler=SurveyDismissal()
            self.assertEqual(handler.observe(Mock(side_effect=[first,first,behind]),'screen',click,guard),behind)
            click.assert_called_once_with((300,400),before_press=guard)
            with self.assertRaises(RuntimeError):
                handler.observe(Mock(return_value=first),'menu',click,guard)
            for changed in ([q,('关闭',(340,400))],behind,[q,('提交',(300,400))]):
                with self.assertRaises(RuntimeError):
                    SurveyDismissal().observe(Mock(side_effect=[first,changed]),'menu',click,guard)
            self.assertEqual(click.call_count,1)
