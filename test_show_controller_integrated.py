import unittest
from show_controller_integrated import *

class TestIntegratedController(unittest.TestCase):
    def setUp(self):
        self.score=SongScore('A',[0,2000,4000,5000],events=[MusicalEvent(1,0,'chord','A','guitar'),MusicalEvent(2,.5,'note','C#2','bass'),MusicalEvent(3,0,'chord','D/F#','guitar')],meters=[MeterChange(1,4,4),MeterChange(3,2,4)],key_changes=[KeyChange(3,2)],default_capo=2)
        self.c=ShowController();self.c.activate('song',self.score);self.c.preload_result(True);self.c.start_pause()
    def test_key_change_waits_for_audio(self):
        cmd=self.c.request_key_change('A#')
        self.assertEqual(self.c.displayed_event(self.score.events[0]),'A')
        self.assertEqual(cmd['transpose_semitones'],1)
        self.c.confirm_key_change(cmd['request_id'],0)
        self.assertEqual(self.c.displayed_event(self.score.events[0]),'A#')
        self.assertEqual(self.c.displayed_event(self.score.events[1]),'D2')
    def test_capo_and_modulation(self):
        self.c.set_musician_capo('g',False)
        self.assertEqual(self.c.displayed_event(self.score.events[0],'g'),'G')
        self.assertEqual(self.c.displayed_event(self.score.events[2],'g'),'D/F#')
        self.c.set_musician_capo('g',True)
        self.assertEqual(self.c.displayed_event(self.score.events[0],'g'),'A')
    def test_timing(self):
        self.assertEqual(self.score.event_time_ms(self.score.events[1]),3000)
    def test_reject_preserves_key(self):
        cmd=self.c.request_key_change('A#');self.c.reject_key_change(cmd['request_id'],'processor busy')
        self.assertEqual(self.c.global_transpose,0)
    def test_state(self):
        self.c.advance(100);self.c.start_pause();self.c.stop_return_zero()
        self.assertEqual(self.c.phase,Phase.INTRO)
    def test_stale_ack(self):
        cmd=self.c.request_key_change('A#')
        with self.assertRaises(ValueError):self.c.confirm_key_change(cmd['request_id']+1,0)
    def test_invalid_meter(self):
        self.score.meters=[MeterChange(1,0,4)]
        with self.assertRaises(ValueError):self.score.validate()
    def test_slash_and_octaves(self):
        self.assertEqual(transpose_chord('Am7/E',1),'A#m7/F')
        self.assertEqual(transpose_note('B1',1),'C2')

if __name__=='__main__':unittest.main()
