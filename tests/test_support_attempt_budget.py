import unittest
from types import SimpleNamespace as NS
from wows_autopilot.battle_support import BattleSupport


class SupportAttemptBudgetTests(unittest.TestCase):
    def fixture(self):
        own=NS(own=True,entity_id=1,alive=True,hp=20000,max_hp=76100,team_id=0,secondary_priority=False,native_xz=None)
        world=NS(source_session='s',battle_serial=1,sequence=1,ships=[own],native_unit_km=.03,
            consumables=[{'icon':'PCY010_RegenCrewPremium','num':4,'currentState':0}])
        frame={'own_ship':{'status':{},'health':{'regenerationHealth':12000,'regenPerUsage':14000}}}
        return BattleSupport(),world,frame

    def test_repeated_unconfirmed_repair_is_bounded_until_inventory_changes(self):
        support,world,frame=self.fixture();support.update(world,frame,0)
        for start in (0,14):
            action=support.propose(world,frame,{'enemies':[]},None,start,None)
            self.assertEqual(action['name'],'repair');support.submitted(action,world,start)
            world.sequence+=1;events=support.update(world,frame,start+3.1)
            self.assertFalse(events[0]['confirmed'])
        self.assertIsNone(support.propose(world,frame,{'enemies':[]},None,100,None))
        world.sequence+=1;world.consumables[0]['num']=3;support.update(world,frame,101)
        self.assertEqual(support.propose(world,frame,{'enemies':[]},None,101,None)['name'],'repair')

    def test_successful_observation_allows_the_next_charge_cycle(self):
        support,world,frame=self.fixture();support.update(world,frame,0)
        action=support.propose(world,frame,{'enemies':[]},None,0,None);support.submitted(action,world,0)
        world.sequence+=1;world.consumables[0].update(num=3,currentState=3)
        self.assertTrue(support.update(world,frame,.5)[0]['confirmed'])
        world.sequence+=1;world.consumables[0]['currentState']=0;support.update(world,frame,100)
        self.assertIsNotNone(support.propose(world,frame,{'enemies':[]},None,100,None))

    def test_two_negative_observations_allow_retry_without_stealing_camera(self):
        support,world,frame=self.fixture();world.consumables=[]
        target=NS(own=False,entity_id=2,alive=True,hp=1000,max_hp=20000,team_id=1,
            secondary_priority=False,kind='Cruiser',distance_km=8,screen_xy=(300,220))
        world.ships.append(target)
        frame['components']={'global':{'stage':[{'data':{'width':1000,'height':1000}}],
            'camera':[{'data':{'isBinocular':True,'isAnimating':False}}]}}
        binding=NS(width=1000,height=1000);support.update(world,frame,0)
        def proposal(t):return support.propose(world,frame,{'enemies':[]},binding,t,2)
        support.submitted(proposal(0),world,0)
        world.sequence+=1;support.update(world,frame,.5)
        self.assertEqual(support.update(world,frame,.95),[])
        world.sequence+=1;target.secondary_priority=None
        self.assertEqual(support.update(world,frame,1.),[])
        target.secondary_priority=False
        world.sequence+=1;self.assertEqual(support.update(world,frame,1.5),[])
        world.sequence+=1;event=support.update(world,frame,2.)[0]
        self.assertTrue(event['early_retry'])
        self.assertIsNone(proposal(2.))
        retry=proposal(2.5)
        self.assertEqual(retry['target_id'],2)
        self.assertEqual(support.marker_hold_seconds(retry,world,2.),.04)
        world.sequence+=1
        self.assertEqual(support.marker_hold_seconds(retry,world,2.5),.125)
        self.assertEqual(support.marker_hold_seconds(dict(retry,target_id=3),world,2.5),.04)
        self.assertEqual(support.marker_hold_seconds(retry,world,4.1),.04)
        target.secondary_priority=True
        world.sequence+=1;support.update(world,frame,2.6)
        self.assertIsNone(proposal(2.6))
        self.assertEqual(support.marker_hold_seconds(retry,world,2.6),.04)

    def test_timeout_or_next_battle_does_not_extend_click(self):
        support,world,frame=self.fixture()
        action=dict(kind='secondary_lock',target_id=2,camera_view='wide')
        support.update(world,frame,0)
        support.submitted(action,world,0)
        world.sequence+=1
        event,=support.update(world,frame,3.1)
        self.assertFalse(event['confirmed'])
        self.assertFalse(event['early_retry'])
        world.sequence+=1
        self.assertEqual(support.marker_hold_seconds(action,world,3.6),.04)
        support.last_marker_miss=(2,world.sequence-1,3.1)
        world.battle_serial+=1
        support.update(world,frame,3.6)
        self.assertIsNone(support.last_marker_miss)

    def test_failed_secondary_target_does_not_consume_another_targets_budget(self):
        support,world,frame=self.fixture();world.consumables=[]
        for ident in (2,3):world.ships.append(NS(own=False,entity_id=ident,alive=True,hp=1000,max_hp=20000,team_id=1,
            secondary_priority=False,kind='Destroyer',distance_km=5,screen_xy=(100*ident,100)))
        frame['components']={'global':{'stage':[{'data':{'width':1000,'height':1000}}]}}
        binding=NS(width=1000,height=1000);support.update(world,frame,0)
        camera={'isBinocular':True,'isAnimating':False}
        frame['components']['global']['camera']=[{'data':camera}]
        for start in (0,14):
            action=support.propose(world,frame,{'enemies':[]},binding,start,2);support.submitted(action,world,start)
            world.sequence+=1;support.update(world,frame,start+3.1)
        self.assertIsNone(support.propose(world,frame,{'enemies':[]},binding,20,2))
        self.assertEqual(support.propose(world,frame,{'enemies':[]},binding,100,3)['target_id'],3)
        self.assertEqual(support.propose(world,frame,{'enemies':[]},binding,18,3)['target_id'],3)
        # Battle 11: failed attempts expire, so the same view retries the target later.
        world.sequence+=1;support.update(world,frame,40)
        self.assertEqual(support.propose(world,frame,{'enemies':[]},binding,40,2)['target_id'],2)
        support.attempts[('secondary_lock',2,'scope')]=2;support.attempt_expiry[('secondary_lock',2,'scope')]=1e9
        camera.update(isBinocular=False,isAnimating=True)
        self.assertIsNone(support.propose(world,frame,{'enemies':[]},binding,100,2))
        camera['isAnimating']=False
        action=support.propose(world,frame,{'enemies':[]},binding,100,2)
        support.submitted(action,world,100)
        self.assertIsNone(support.confirmed_target)
        world.sequence+=1;world.ships[1].secondary_priority=True
        self.assertTrue(support.update(world,frame,101)[0]['confirmed'])

    def secondary_fixture(self,kind3='Cruiser'):
        support,world,frame=self.fixture();world.consumables=[]
        for ident,kind in ((2,'Cruiser'),(3,kind3)):world.ships.append(NS(own=False,entity_id=ident,alive=True,hp=1000,
            max_hp=20000,team_id=1,secondary_priority=ident==2,kind=kind,distance_km=5,screen_xy=(100*ident,100)))
        frame['components']={'global':{'stage':[{'data':{'width':1000,'height':1000}}],
            'camera':[{'data':{'isBinocular':False,'isAnimating':False}}]}}
        support.update(world,frame,0)
        return support,world,frame,NS(width=1000,height=1000)

    def test_accepted_formal_mark_replaces_a_healthy_prior_mark(self):
        support,world,frame,binding=self.secondary_fixture()
        self.assertEqual(support.confirmed_target,2)
        action=support.propose(world,frame,{'enemies':[]},binding,1,3,resource='secondary_lock')
        self.assertEqual((action['kind'],action['target_id']),('secondary_lock',3))

    def test_confirmed_secondary_priority_is_not_ping_ponged(self):
        # Live battle 8: requests alternated 44795/44786 and each click moved the priority.
        support,world,frame,binding=self.secondary_fixture()
        self.assertEqual(support.confirmed_target,2)
        self.assertIsNone(support.propose(world,frame,{'enemies':[]},binding,1,3))
        self.assertEqual(support.last_secondary_reason,'retain_confirmed_secondary_priority')

    def test_torpedo_emergency_may_take_over_confirmed_secondary_priority(self):
        support,world,frame,binding=self.secondary_fixture('Destroyer')
        world.ships[1].kind='Battleship'
        self.assertEqual(support.propose(world,frame,{'enemies':[]},binding,1,3)['target_id'],3)


if __name__=='__main__':unittest.main()
