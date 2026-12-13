import struct,unittest
from types import SimpleNamespace as NS
from wows_autopilot.replicated_motion import ReplicatedMotion
from wows_autopilot.live_replay_stream import ReplayPacket


class ReplicatedMotionTests(unittest.TestCase):
    def setUp(self):
        self.cache=ReplicatedMotion('13699633');self.stream=('file','arena')
        self.world=NS(source_session='s',battle_serial=1,sequence=1,game_clock=100.,age_seconds=0.,
            ships=[NS(entity_id=7,replicated_entity_id=123,alive=True)])
        self.cache.bind_visible(self.world,self.stream)

    def position(self,entity=123,clock=50):
        return ReplayPacket(10,clock,struct.pack('<II9fB',entity,1,2.,0.,3.,0.,0.,0.,.1,0.,0.,0))

    def test_delayed_observation_preserves_raw_meaning_and_unchanged_fields(self):
        self.cache.ingest(ReplayPacket(7,10,struct.pack('<IIIb',123,10,1,-1)),self.stream)
        self.cache.ingest(self.position(),self.stream)
        result=self.cache.observation(7,100.1,(50.2,50.5),caught_up=True)
        self.assertEqual(result['state'],'delayed_motion_observation')
        self.assertEqual(result['fields']['engineDir']['last_change_clock'],10)
        self.assertNotIn('serverSpeedRaw',result['fields'])
        self.assertFalse(result['engine_direction_is_velocity_sign'])
        self.assertFalse(result['position_is_current'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_stale_binding_backlog_unknown_clock_and_old_position_cannot_be_current(self):
        self.cache.ingest(self.position(),self.stream)
        for now,bounds,caught,state in ((102,(50,51),True,'waiting_for_fresh_visible_binding'),
            (100,(50,51),False,'historical_backlog_not_current'),(100,None,True,'waiting_for_clock_alignment'),
            (100,(49,50),True,'clock_alignment_inconsistent'),(100,(53,54),True,'motion_observation_expired')):
            self.assertEqual(self.cache.observation(7,now,bounds,caught_up=caught)['state'],state)

    def test_visibility_loss_and_new_battle_clear_state(self):
        self.cache.ingest(self.position(),self.stream)
        self.world.sequence=2;self.world.ships=[];self.cache.bind_visible(self.world,self.stream)
        self.assertEqual(self.cache.states,{})
        self.cache.ingest(self.position(),self.stream);self.assertEqual(self.cache.states,{})
        self.world.battle_serial=2;self.cache.bind_visible(self.world,('file','other_arena'))
        with self.assertRaises(ValueError):self.cache.ingest(self.position(),self.stream)

    def test_properties_newer_than_position_are_not_backdated(self):
        self.cache.ingest(self.position(),self.stream)
        self.cache.ingest(ReplayPacket(7,51,struct.pack('<IIIb',123,10,1,-1)),self.stream)
        self.assertNotIn('engineDir',self.cache.observation(7,100,(51,51.1),caught_up=True)['fields'])
        self.cache.ingest(self.position(clock=51),self.stream)
        self.assertIn('engineDir',self.cache.observation(7,100,(51,51.1),caught_up=True)['fields'])


if __name__=='__main__':unittest.main()
