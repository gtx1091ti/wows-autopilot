"""Version and numeric account id in battle logs, without touching the game."""
from datetime import datetime
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest

from wows_autopilot.log_identity import recorder_identity
from wows_autopilot.sandbox_replay_codec import KEY_INTERVAL, SandboxReplayWriter, iter_frames, iter_lines

ROOT = Path(__file__).resolve().parents[1]


class RecorderIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task = self.root/'auto-task.json'
        self.profile = self.root/'profile'
        self.profile.mkdir()
        (self.root/'version.txt').write_text('1.2.3\n', encoding='ascii')

    def heartbeat(self, **changes):
        state = dict(schema=3, at=1000., account={'id': 2000000001., 'realm': 'ASIA'})
        state.update(changes)
        self.task.write_text(json.dumps(state), encoding='utf8')

    def identity(self):
        return recorder_identity(self.root, self.task, self.profile, now=1004.)

    def account(self):
        return {k: v for k, v in self.identity().items() if k != 'entry'}

    def preference(self, account):
        (self.profile/f'chat_pref_{account}_wowsasia.loc.xml').write_text('private chat settings')

    def test_current_client_account_wins_over_stored_files(self):
        self.heartbeat()
        self.preference(2000000009)
        self.assertEqual(self.account(), dict(version='1.2.3', account_id=2000000001, realm='ASIA',
                                               account_source='client'))

    def test_unusable_heartbeat_uses_only_an_unambiguous_profile(self):
        for changes in (dict(at=900.), dict(schema=2), dict(account=None), dict(account={'id': True}),
                        dict(account={'id': 1.5}), dict(account={'id': -4}), dict(account={'id': 'name'})):
            with self.subTest(changes=changes):
                self.heartbeat(**changes)
                self.assertIsNone(self.identity()['account_id'])
        self.preference(2000000009)
        self.assertEqual(self.account(), dict(version='1.2.3', account_id=2000000009, realm='wowsasia',
                                               account_source='profile'))
        self.preference(2000000010)  # cannot tell which one is logged in
        self.assertIsNone(self.identity()['account_id'])

    def test_launch_entry_record(self):
        for mode, entry in (('external', 'external'), ('internal', 'internal'), ('other', None)):
            self.task.write_text(json.dumps(dict(schema=3, at=1000., control_mode=mode)))
            self.assertEqual(self.identity()['entry'], entry)

    def test_missing_sources_never_raise(self):
        (self.root/'version.txt').unlink()
        self.profile.rmdir()
        self.assertEqual(self.account(), dict(version='dev', account_id=None, realm=None, account_source=None))
        self.task.write_bytes(b'{"schema":')
        self.assertIsNone(self.identity()['account_id'])

    def test_log_repeats_identity_only_in_key_frames(self):
        self.heartbeat()
        recorder = self.identity()
        path = self.root/'r.jsonl.zst'
        shared = {'source_frame': 0, 'state': 'running'}
        with SandboxReplayWriter(path, recorder=recorder) as writer:
            for i in range(KEY_INTERVAL+3):
                writer.write_frame(dict(shared, source_frame=i))
        self.assertNotIn('recorder', shared)  # the live status page shares this state
        frames = list(iter_frames(path, strict=True))
        self.assertTrue(all(f['recorder'] == recorder for f in frames))
        self.assertEqual(sum(b'"recorder"' in row for row in iter_lines(path)), 2)


class ClientAccountTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'auto-task.json'
        self.rows = [{'simple': NS(dbId=2000000001., name='nickname'), 'realm': NS(realm='ASIA')}]
        utils = NS(getModDir=lambda: tmp.name, timeNowUTC=lambda: datetime(2027, 1, 1),
                   getTimeFromGameStart=lambda: 12., jsonEncode=json.dumps)
        self.mod = runpy.run_path(str(ROOT/'sandbox/AutoTask/Main.py'), init_globals=dict(
            utils=utils, constants=NS(UiComponents=NS(userPrefs='prefs', accountSimple='simple', accountRealm='realm')),
            events=NS(), callbacks=NS(perTick=lambda cb: 1),
            dataHub=NS(getSingleEntity=lambda key: None, getEntityCollections=self.collection)))['instance']

    def collection(self, name):
        if name != 'accountSelf':
            raise RuntimeError('not in this fixture')
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows

    def written(self):
        self.mod.write()
        return json.loads(self.path.read_bytes())['account']

    def test_port_account_is_kept_in_battle_and_cleared_after_logout(self):
        account = {'id': 2000000001, 'realm': 'ASIA'}
        self.assertEqual(self.written(), account)
        self.assertNotIn('nickname', self.path.read_text())
        self.mod.in_battle = True
        for rows in ([], RuntimeError('no port entity')):
            self.rows = rows
            self.assertEqual(self.written(), account)
        self.mod.in_battle = False
        self.assertIsNone(self.written())

    def test_account_failure_does_not_stop_the_heartbeat(self):
        for rows in ([{}], [{'simple': NS(dbId=None)}], RuntimeError('unavailable'), None):
            with self.subTest(rows=rows):
                self.rows = rows
                self.assertIsNone(self.written())
        self.rows = [{'simple': NS(dbId=2000000002)}]
        self.assertEqual(self.written(), {'id': 2000000002, 'realm': None})


if __name__ == '__main__':
    unittest.main()
