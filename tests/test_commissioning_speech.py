from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.commissioning.speech import SpeechPrompter, AnnouncementError
import test_motion_sequence as sequence_tests


class SpeechTests(unittest.TestCase):
    def speaker(self, fail=False):
        self.events=[]
        events=self.events
        class Engine:
            def __init__(self,_):events.append('load')
            def synthesize(self,text,voice):
                events.append('synthesize')
                if fail:raise RuntimeError('fake failure')
                return np.ones(20,dtype=np.float32),16000
            def close(self):events.append('engine_close')
        class Audio:
            def __init__(self,_):pass
            def reserve(self):events.append('reserve')
            def play(self,*args):events.append('play_finished')
            def close(self):events.append('audio_close')
        config=SimpleNamespace(tts_config='unused',max_speak_seconds=10,voice='test')
        return SpeechPrompter('.',config=config,engine_factory=Engine,audio_factory=Audio,normalizer=lambda s:s)

    def test_model_reused_audio_released_after_each_completed_prompt(self):
        speaker=self.speaker()
        for _ in range(2):
            speaker.say('test')
            self.assertEqual(self.events[-2:],['play_finished','audio_close'])
        self.assertEqual(self.events.count('load'),1)
        self.assertEqual(self.events.count('reserve'),2)
        speaker.close()
        self.assertEqual(self.events[-1],'engine_close')

    def test_failed_speech_releases_audio_and_fails_closed(self):
        speaker=self.speaker(fail=True)
        with self.assertRaises(AnnouncementError):speaker.say('test')
        self.assertEqual(self.events[-1],'audio_close')
        self.assertNotIn('play_finished',self.events)
        speaker.close()

    def test_each_joint_announced_before_motion(self):
        helper=sequence_tests.SequenceTests();config=helper.config();motion=sequence_tests.FakeMotion(config)
        counts=[]
        result=helper.run_sequence(motion,config,announce=lambda text:counts.append(len(motion.calls)))
        self.assertTrue(result['success'])
        self.assertEqual(counts,[0,2,2,4,4,6,6,8,8,10,10,12])

    def test_failed_joint_prompt_prevents_that_joint_and_remaining_motion(self):
        helper=sequence_tests.SequenceTests();config=helper.config();motion=sequence_tests.FakeMotion(config)
        def announce(text):
            if motion.calls:raise AnnouncementError('fake playback failure')
        result=helper.run_sequence(motion,config,announce=announce)
        self.assertFalse(result['success'])
        self.assertEqual(len(motion.calls),2)
        self.assertEqual(len(result['not_tested']),5)
