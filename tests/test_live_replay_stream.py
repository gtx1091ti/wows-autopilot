import struct,tempfile,unittest
from pathlib import Path
from wows_autopilot.live_replay_stream import RawPacketDecoder,LiveReplayTail


def packet(kind,clock,payload):return struct.pack('<IIf',len(payload),kind,clock)+payload


class LiveReplayStreamTests(unittest.TestCase):
    def test_every_fragment_boundary_preserves_exact_packets(self):
        data=packet(22,0.,b'version')+packet(10,1.,bytes(range(45)))+packet(7,1.25,b'property')
        expected=RawPacketDecoder().feed(data)
        for split in range(len(data)+1):
            decoder=RawPacketDecoder();actual=decoder.feed(data[:split])+decoder.feed(data[split:])
            self.assertEqual(actual,expected);self.assertEqual(decoder.buffer,b'')

    def test_oversized_and_nonfinite_headers_fail_without_scanning_for_a_new_header(self):
        for data in (struct.pack('<IIf',5000000,1,0),struct.pack('<IIf',0,1,float('nan'))):
            with self.assertRaises(ValueError):RawPacketDecoder().feed(data)

    def test_backlog_partial_append_and_no_growth_never_claim_current_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'temp.wowsreplay';data=packet(10,1.,bytes(range(45)))+packet(7,2.,b'property')
            path.write_bytes(data[:-3]);tail=LiveReplayTail(path,max_read_bytes=64,clock=lambda:10.)
            a=tail.poll();self.assertFalse(a['caught_up_to_observed_file'])
            b=tail.poll();self.assertTrue(b['caught_up_to_observed_file']);self.assertGreater(b['trailing_partial_bytes'],0)
            self.assertEqual(tail.poll()['packets'],())
            with path.open('ab') as source:source.write(data[-3:])
            c=tail.poll();self.assertEqual(c['packets'][0].clock,2.)
            self.assertFalse(c['absolute_state_age_verified']);self.assertFalse(c['weapon_release_authorized'])

    def test_truncation_requires_a_new_reader_and_battle_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'temp.wowsreplay';path.write_bytes(packet(10,1.,b'abc'))
            tail=LiveReplayTail(path);tail.poll();path.write_bytes(b'')
            with self.assertRaisesRegex(ValueError,'truncated'):tail.poll()
            path.write_bytes(packet(10,2.,b'abcdef'))
            with self.assertRaisesRegex(ValueError,'invalidated'):tail.poll()


if __name__=='__main__':unittest.main()
