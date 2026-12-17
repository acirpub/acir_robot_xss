"""Hardware-free behavioral checks, not physical robot certification."""
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from capabilities import Vision, VisionConfig, Motion, MotionConfig, JointConfig, JointTarget, Display
from capabilities._support import DeviceLock
from capabilities.types import CapabilityError, Code
from capabilities.display.backends.opencv import _uniformly_scaled
from intelligence.speech.vad.segmenter import Segmenter
from intelligence.speech.text_normalizer import normalize


def until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError("Condition did not become true")


class FakeBus:
    def __init__(self, config):
        self.values = {j.servo_id: 0 for j in config.joints}
        self.writes = []; self.stops = []
        self.respond = True; self.follow = True; self.closed = False
    def open(self): pass
    def read(self, sid): return self.values[sid] if self.respond else None
    def move(self, sid, position, velocity):
        self.writes.append((sid, position, velocity))
        if self.follow: self.values[sid] = position
    def stop(self, sid, mode): self.stops.append((sid, mode))
    def close(self): self.closed = True


class MotionTests(unittest.TestCase):
    def setUp(self):
        config = MotionConfig(joints=(
            JointConfig('head_yaw', 102, -1, 1, 1, direction=-1),
            JointConfig('left_arm_swing', 103, -.5, 1.5, 1, stop_mode='release'),
            JointConfig('left_arm_point', 106, 0, 2, 1)), poll_interval=.01)
        self.bus = FakeBus(config)
        self.motion = Motion(config, bus_factory=lambda _: self.bus)
        self.motion.start()
    def tearDown(self): self.motion.close()

    def test_capability_and_startup_does_not_move(self):
        self.assertEqual(len(self.motion.get_capabilities()), 3)
        self.assertEqual(self.bus.writes, [])

    def test_inversion_round_trip_and_two_feedback_hits(self):
        result = self.motion.move([JointTarget('head_yaw', .3, .5)]).wait(2)
        self.assertEqual(result.code, Code.OK)
        self.assertAlmostEqual(self.bus.writes[-1][1], -.3)
        self.assertAlmostEqual(self.motion.get_status()[0].position, .3)
        self.assertIn((102, 'hold'), self.bus.stops)

    def test_preflight_all_or_no_command(self):
        with self.assertRaises(CapabilityError):
            self.motion.set_positions([JointTarget('head_yaw', .2, .5), JointTarget('left_arm_point', 3, .5)])
        self.assertEqual(self.bus.writes, [])

    def test_one_missed_preflight_reply_is_retried_before_send(self):
        original = self.motion._read
        attempts = [0]
        def read(name):
            if threading.current_thread() is threading.main_thread() and attempts[0] == 0:
                attempts[0] += 1
                raise CapabilityError(Code.DEVICE_ERROR, f'No fresh feedback: {name}')
            return original(name)
        self.motion._read = read
        result = self.motion.set_positions([JointTarget('head_yaw', .2, .5)])
        self.assertEqual(result.code, Code.OK)
        self.assertEqual(attempts[0], 1)
        self.assertEqual(len(self.bus.writes), 1)

    def test_persistent_preflight_failure_still_sends_nothing(self):
        self.motion._read = lambda name: (_ for _ in ()).throw(
            CapabilityError(Code.DEVICE_ERROR, f'No fresh feedback: {name}'))
        with self.assertRaises(CapabilityError):
            self.motion.set_positions([JointTarget('head_yaw', .2, .5)])
        self.assertEqual(self.bus.writes, [])

    def test_stream_position_uses_fresh_cached_feedback_without_uart_preflight(self):
        with self.motion._guard:
            self.motion._positions['head_yaw'] = (
                0.0, time.monotonic(), time.time()
            )
        self.motion._read = lambda name: (_ for _ in ()).throw(
            CapabilityError(Code.DEVICE_ERROR, f'No fresh feedback: {name}'))
        result = self.motion.set_stream_positions([
            JointTarget('head_yaw', .2, .5)
        ])
        self.assertEqual(result.code, Code.OK)
        self.assertEqual(len(self.bus.writes), 1)

    def test_missing_joint_rejected(self):
        with self.assertRaises(CapabilityError) as error:
            self.motion.move([JointTarget('right_arm_point', .1, .5)])
        self.assertEqual(error.exception.code, Code.UNSUPPORTED)

    def test_busy_cancel_and_unrelated_joint_can_move(self):
        self.bus.follow = False
        task = self.motion.move([JointTarget('head_yaw', .6, .5)])
        with self.assertRaises(CapabilityError) as error:
            self.motion.set_positions([JointTarget('head_yaw', .2, .5)])
        self.assertEqual(error.exception.code, Code.BUSY)
        self.motion.set_positions([JointTarget('left_arm_swing', .2, .5)])
        task.cancel()
        self.assertEqual(task.wait(2).code, Code.CANCELLED)
        self.assertIn((102, 'hold'), self.bus.stops)

    def test_stop_one_joint_cancels_entire_task(self):
        self.bus.follow = False
        task = self.motion.move([JointTarget('head_yaw', .6, .5), JointTarget('left_arm_swing', .5, .5)])
        self.motion.stop(['head_yaw'])
        self.assertEqual(task.wait(2).code, Code.CANCELLED)
        self.assertIn((103, 'release'), self.bus.stops)

    def test_timeout_is_failure_not_cached_success(self):
        self.bus.follow = False
        result = self.motion.move([JointTarget('head_yaw', .6, .5)], timeout=.08).wait(2)
        self.assertEqual(result.code, Code.TIMEOUT)
        self.assertIn('head_yaw', result.data)

    def test_warn_arrival_policy_reports_but_does_not_fail(self):
        from dataclasses import replace
        self.motion.close()
        config = replace(self.motion.config, arrival_policy='warn')
        self.bus = FakeBus(config); self.bus.follow = False
        self.motion = Motion(config, bus_factory=lambda _: self.bus)
        self.motion.start()
        result = self.motion.move([JointTarget('head_yaw', .6, .5)], timeout=.08).wait(2)
        self.assertEqual(result.code, Code.OK)
        self.assertIn('not verified', result.message)
        self.assertIn('head_yaw', result.data)
        self.assertIn((102, 'hold'), self.bus.stops)

    def test_tolerance_crossing_does_not_stop_a_still_moving_servo(self):
        # Continuously oscillates INSIDE the tolerance but is never settled.
        # The former two-hits-only rule would incorrectly declare completion.
        original = self.bus.read
        count = [0]
        active = [False]
        def read(sid):
            if sid != 102 or not active[0]: return original(sid)
            count[0] += 1
            return -.2 + (.01 if count[0] % 2 else -.01)
        old_move = self.bus.move
        def move(sid, position, velocity):
            old_move(sid, position, velocity)
            if sid == 102: active[0] = True
        self.bus.move, self.bus.read = move, read
        result = self.motion.move([JointTarget('head_yaw', .2, .5)], timeout=.12).wait(2)
        self.assertEqual(result.code, Code.TIMEOUT)

    def test_missing_fresh_feedback_invalid_and_no_send(self):
        self.bus.respond = False
        with self.assertRaises(CapabilityError):
            self.motion.move([JointTarget('head_yaw', .2, .5)])
        until(lambda: not self.motion.get_status()[0].position_valid)
        self.assertTrue(math.isnan(self.motion.get_status()[0].position))

    def test_one_missed_poll_during_motion_does_not_permanently_fault_joint(self):
        original_read = self.bus.read
        miss = [False]
        original_move = self.bus.move
        def move(sid, position, velocity):
            original_move(sid, position, velocity)
            if sid == 102: miss[0] = True
        def read(sid):
            if sid == 102 and miss[0]:
                miss[0] = False
                return None
            return original_read(sid)
        self.bus.move, self.bus.read = move, read
        result = self.motion.move([JointTarget('head_yaw', .2, .5)]).wait(2)
        self.assertEqual(result.code, Code.OK)
        self.assertNotEqual(self.motion.get_status()[0].state, 'ERROR')

    def test_stop_failure_faults_joint_and_fails_task(self):
        def fail(*_): raise OSError('stop ack missing')
        self.bus.stop = fail
        task = self.motion.move([JointTarget('head_yaw', .2, .5)])
        self.assertEqual(task.wait(2).code, Code.DEVICE_ERROR)
        self.assertEqual(self.motion.get_status()[0].state, 'ERROR')
        self.bus.stop = lambda *_: None

    def test_legacy_no_ack_is_strict_by_default_and_explicit_when_opted_in(self):
        from dataclasses import replace
        self.bus.stop = lambda *_: {'status': 'sent_unconfirmed'}
        task = self.motion.move([JointTarget('head_yaw', .2, .5)])
        self.assertEqual(task.wait(2).code, Code.DEVICE_ERROR)
        self.bus.stop = lambda *_: None
        self.motion.close()
        self.motion.config = replace(self.motion.config, require_stop_ack=False)
        self.motion.start()
        self.bus.stop = lambda *_: {'status': 'sent_unconfirmed'}
        result = self.motion.move([JointTarget('head_yaw', .4, .5)]).wait(2)
        self.assertEqual(result.code, Code.OK)
        self.assertIn('NOT confirmed', result.message)
        self.assertEqual(result.data['head_yaw']['status'], 'sent_unconfirmed')


class FakeCapture:
    def __init__(self): self.closed = False
    def read(self):
        time.sleep(.01)
        return np.ones((24, 32, 3), dtype=np.uint8)
    def close(self): self.closed = True


class VisionTests(unittest.TestCase):
    def test_single_capture_shared_subscribers_and_device_lock(self):
        created = []
        def factory(_):
            cap = FakeCapture(); created.append(cap); return cap
        vision = Vision(VisionConfig(device=9876), capture_factory=factory)
        a, b = [], []
        vision.subscribe_frames(a.append); vision.subscribe_frames(b.append)
        vision.start(); vision.start()
        other = Vision(VisionConfig(device=9876), capture_factory=factory)
        try:
            with self.assertRaises(CapabilityError): other.start()
            until(lambda: a and b)
            self.assertEqual(len(created), 1)
            self.assertFalse(vision.get_latest_frame().image.flags.writeable)
            self.assertEqual(vision.get_status()['width'], 32)
        finally:
            vision.close()
        self.assertTrue(created[0].closed)
        other.start(); other.close()

    def test_reconnect_without_old_frame_republication(self):
        calls = []
        def factory(_):
            calls.append(1)
            if len(calls) == 1: raise OSError('unplugged')
            return FakeCapture()
        vision = Vision(VisionConfig(device=9877, reconnect_interval=.03), capture_factory=factory)
        vision.start()
        try:
            until(lambda: vision.get_status()['state'] == 'STREAMING')
            self.assertGreaterEqual(len(calls), 2)
        finally: vision.close()


class SegmentTests(unittest.TestCase):
    def test_prebuffer_does_not_duplicate_current_chunk(self):
        s = Segmenter(10, .2, .2, .1, 10)
        s.feed(np.array([1, 2]), False)
        s.feed(np.array([3, 4]), True)
        result = s.feed(np.array([5, 6]), False)
        np.testing.assert_array_equal(result, [1, 2, 3, 4, 5, 6])

    def test_chinese_decimal_and_year(self):
        self.assertEqual(normalize('10.2摄氏度'), '十点二摄氏度')
        self.assertEqual(normalize('二〇一六年，2016年'), '二零一六年,二零一六年')
        self.assertIn('三百四十', normalize('340人'))
        self.assertEqual(normalize('12.3%'), '百分之十二点三')


class FakeAudio:
    def __init__(self, config): self.callback = None; self.closed = False; self.played = []
    def open(self, callback): self.callback = callback
    def play(self, audio, rate, speed, interrupted):
        self.played.append(audio)
        deadline = time.monotonic() + .05
        while not interrupted() and time.monotonic() < deadline: time.sleep(.005)
    def close(self): self.closed = True


class AudioCapabilityTests(unittest.TestCase):
    def test_first_output_buffer_time_without_real_audio(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from capabilities.audio.devices import AudioDevices

        class Stop(Exception):
            pass

        class Stream:
            def __init__(self, **kw):
                self.kw = kw

            def __enter__(self):
                try:
                    for _ in range(2):
                        self.kw["callback"](np.zeros((16, 1), np.float32), 16, None, False)
                except Stop:
                    self.kw["finished_callback"]()
                return self

            def __exit__(self, *args):
                pass

        fake = SimpleNamespace(OutputStream=Stream, CallbackStop=Stop)
        devices = AudioDevices(SimpleNamespace(output_device=None))
        with patch.dict("sys.modules", {"sounddevice": fake}), patch(
                "capabilities.audio.devices.time", monotonic=Mock(return_value=42.)) as clock:
            first = devices.play(np.ones(32), 16000, 1., lambda: False)
        self.assertEqual(first, 42.)
        clock.monotonic.assert_called_once()

    def test_capture_is_broadcast_as_immutable_timestamped_pcm(self):
        from capabilities import Audio, AudioConfig

        backend = FakeAudio(None)
        audio = Audio(
            AudioConfig(sample_rate=16000, channels=2, channel_index=1),
            backend_factory=lambda _: backend,
        )
        received_a, received_b = [], []
        audio.start()
        sub_a = audio.subscribe_capture(received_a.append)
        sub_b = audio.subscribe_capture(received_b.append)
        try:
            backend.callback(np.ones((160, 2), np.float32), "")
            until(lambda: received_a and received_b)
            self.assertEqual(received_a[0].sequence, received_b[0].sequence)
            self.assertEqual(received_a[0].sample_rate, 16000)
            self.assertEqual(received_a[0].channels, 2)
            self.assertFalse(received_a[0].samples.flags.writeable)
        finally:
            sub_a.close(); sub_b.close(); audio.close()


class FakeASR:
    def __init__(self, _): self.started = threading.Event(); self.release = threading.Event(); self.block = False
    def recognize(self, audio):
        self.started.set()
        if self.block: self.release.wait(2)
        return '你好小算算'
    def close(self): pass


class FakeVAD:
    def __init__(self, _): pass
    def speech(self, audio, sample_rate): return bool(audio[-80:].mean() > .5)
    def reset(self): pass
    def close(self): pass


class FakeTTS:
    def __init__(self, _): self.started = threading.Event(); self.release = threading.Event(); self.block = False; self.fail = False
    def synthesize(self, text, voice):
        self.started.set()
        if self.block: self.release.wait(2)
        if self.fail: raise OSError('TTS backend failed')
        return np.zeros(800, np.float32), 16000
    def close(self): pass


class SpeechTests(unittest.TestCase):
    def setUp(self):
        from dataclasses import replace
        from capabilities import Audio, AudioConfig
        from intelligence import Speech, SpeechConfig
        config = SpeechConfig('unused', 'unused', 'unused', check_interval=.01,
                              window_seconds=.01, min_speech_seconds=.01,
                              silence_seconds=.02)
        self.asr, self.tts, self.backend = FakeASR(None), FakeTTS(None), FakeAudio(config)
        self.audio = Audio(AudioConfig(), backend_factory=lambda _: self.backend)
        self.speech = Speech(self.audio, config, asr_factory=lambda _: self.asr,
                             vad_factory=FakeVAD, tts_factory=lambda _: self.tts)
        self.speech.start()

    def tearDown(self):
        self.asr.release.set(); self.tts.release.set(); self.speech.close()

    def feed(self):
        self.backend.callback(np.ones((160, 1), np.float32), "")
        self.backend.callback(np.zeros((160, 1), np.float32), "")
        self.backend.callback(np.zeros((160, 1), np.float32), "")

    def test_warmup_is_silent_and_does_not_claim_playback(self):
        self.assertFalse(self.tts.started.is_set())
        self.assertGreaterEqual(self.speech.warmup_tts(), 0.)
        self.assertTrue(self.tts.started.is_set())
        self.assertEqual(self.backend.played, [])
        self.assertEqual(self.speech.get_status()["speak_state"], "IDLE")
        self.assertIsNone(self.speech._task)

    def test_warmup_error_does_not_poison_later_playback(self):
        self.tts.fail = True
        with self.assertRaises(OSError):
            self.speech.warmup_tts()
        self.assertFalse(self.backend.played)
        self.tts.fail = False
        self.backend.play = lambda *args: time.monotonic()
        task = self.speech.speak("你好")
        self.assertEqual(task.wait(2).code, Code.OK)
        self.assertLessEqual(task.synthesis_started, task.pcm_ready)
        self.assertLessEqual(task.pcm_ready, task.first_buffer)

    def test_asr_shared_and_disable_inflight_result(self):
        a, b = [], []
        self.speech.subscribe_asr(a.append); self.speech.subscribe_asr(b.append)
        self.asr.block = True
        self.feed(); self.assertTrue(self.asr.started.wait(2))
        self.speech.set_asr_enabled(False); self.asr.release.set()
        time.sleep(.1)
        self.assertEqual(a, []); self.assertEqual(b, [])
        self.speech.set_asr_enabled(True); self.feed()
        until(lambda: a and b)
        self.assertEqual(a[0].utterance_id, b[0].utterance_id)
        self.assertTrue(a[0].speech_intervals)
        start, end = a[0].speech_intervals[0]
        self.assertAlmostEqual(end - start, .01, places=4)
        self.assertLessEqual(end, time.monotonic())

    def test_proactive_speech_requires_quiet_and_preserves_asr(self):
        with self.assertRaises(CapabilityError):
            self.speech.speak("hello", quiet_seconds=0.)
        self.backend.callback(np.ones((160, 1), np.float32), "")
        until(lambda: self.speech.get_status()["speech_active"])
        epoch = self.speech._epoch
        with self.assertRaises(CapabilityError) as error:
            self.speech.speak("hello", quiet_seconds=0.)
        self.assertEqual(error.exception.code, Code.BUSY)
        self.assertEqual(self.speech._epoch, epoch)
        self.backend.callback(np.zeros((160, 1), np.float32), "")
        self.backend.callback(np.zeros((160, 1), np.float32), "")
        until(lambda: self.speech.get_status()["quiet_seconds"] >= .02)
        self.assertEqual(self.speech.speak("hello", quiet_seconds=.01).wait().code, Code.OK)

    def test_busy_and_cancel_does_not_release_while_synthesis_active(self):
        self.tts.block = True
        task = self.speech.speak('hello')
        self.assertTrue(self.tts.started.wait(2))
        task.cancel()
        with self.assertRaises(TimeoutError): task.wait(.02)
        with self.assertRaises(CapabilityError): self.speech.speak('again')
        self.tts.release.set()
        self.assertEqual(task.wait(2).code, Code.CANCELLED)
        self.assertEqual(self.backend.played, [])
        self.assertEqual(self.speech.get_status()['asr_state'], 'LISTENING')

    def test_failure_cleans_gate_but_does_not_reenable_disabled_asr(self):
        self.speech.set_asr_enabled(False)
        self.tts.fail = True
        self.assertEqual(self.speech.speak('hello').wait(2).code, Code.DEVICE_ERROR)
        self.assertEqual(self.speech.get_status()['asr_state'], 'DISABLED')
        self.assertEqual(self.speech.get_status()['speak_state'], 'IDLE')

    def test_success_waits_for_playback(self):
        task = self.speech.speak('hello')
        self.assertEqual(task.wait(2).code, Code.OK)
        self.assertEqual(len(self.backend.played), 1)

    def test_configured_voice_is_forwarded_and_unknown_voice_is_rejected(self):
        from dataclasses import replace
        self.speech.close()
        self.speech.config = replace(self.speech.config, voices=("zf_001", "zm_010"))
        self.speech.start()
        self.assertEqual(self.speech.speak('hello', voice="zm_010").wait(2).code, Code.OK)
        self.assertEqual(self.speech.get_capabilities()["voices"], ["zf_001", "zm_010"])
        with self.assertRaises(CapabilityError) as exc:
            self.speech.speak('hello', voice="absent")
        self.assertEqual(exc.exception.code, Code.UNSUPPORTED)

    def test_close_and_restart_resets_workers_and_preserves_asr_setting(self):
        self.speech.close()
        self.speech.start()
        self.assertEqual(self.speech.get_status()['asr_state'], 'LISTENING')
        self.speech.set_asr_enabled(False)
        self.speech.close(); self.speech.start()
        self.assertEqual(self.speech.get_status()['asr_state'], 'DISABLED')

    def test_asr_only_does_not_initialize_missing_tts(self):
        from dataclasses import replace
        self.speech.close()
        self.speech.config = replace(self.speech.config, enable_tts=False)
        def fail(_): raise AssertionError('Disabled TTS must not initialize')
        a, b, _ = self.speech._factories
        self.speech._factories = (a, b, fail)
        self.speech.start()
        with self.assertRaises(CapabilityError) as exc:
            self.speech.speak('hello')
        self.assertEqual(exc.exception.code, Code.UNSUPPORTED)

    def test_tts_only_does_not_initialize_asr_vad_or_input_stream(self):
        from dataclasses import replace
        from capabilities import Audio, AudioConfig
        self.speech.close()
        self.speech.config = replace(self.speech.config, enable_asr=False)
        def fail(_): raise AssertionError('Disabled ASR/VAD must not initialize')
        _, _, tts = self.speech._factories
        self.backend.callback = None
        self.audio = Audio(AudioConfig(capture_enabled=False),
                           backend_factory=lambda _: self.backend)
        self.speech.audio = self.audio
        self.speech._factories = (fail, fail, tts)
        self.speech.start()
        self.assertIsNone(self.backend.callback)
        self.assertEqual(self.speech.get_status()['asr_state'], 'UNAVAILABLE')
        self.assertEqual(self.speech.speak('hello').wait(2).code, Code.OK)

    def test_disabled_during_speech_stays_disabled_after_success(self):
        self.tts.block = True
        task = self.speech.speak('hello')
        self.assertTrue(self.tts.started.wait(2))
        self.speech.set_asr_enabled(False)
        self.tts.release.set()
        self.assertEqual(task.wait(2).code, Code.OK)
        self.assertEqual(self.speech.get_status()['asr_state'], 'DISABLED')

class FakeDisplay:
    def __init__(self, _): self.frames = []; self.closed = False
    def open(self): pass
    def present(self, image): self.frames.append(image)
    def close(self): self.closed = True


class SizedFakeDisplay(FakeDisplay):
    def get_size(self): return (1280, 720)


class FakePlayer:
    def __init__(self, _):
        self.opened = None; self.loaded = []; self.overlays = []; self.closed = False
    def open(self, path): self.opened = path
    def get_size(self): return (1024, 600)
    def load(self, path): self.loaded.append(path)
    def set_overlay(self, data, width, height): self.overlays.append((data, width, height))
    def alive(self): return not self.closed
    def close(self): self.closed = True


class DisplayTests(unittest.TestCase):
    def test_qt_logical_pixel_fullscreen_geometry_is_recognized(self):
        self.assertTrue(_uniformly_scaled(1024, 600, 923, 541))
        self.assertFalse(_uniformly_scaled(1024, 600, 923, 500))

    def test_default_duration_and_text_alignment(self):
        from dataclasses import replace
        backend = FakeDisplay(None)
        config = replace(Display().config, default_text_duration=.04)
        display = Display(config, display_factory=lambda _: backend)
        display.start()
        try:
            display.set_text('top', 'status', alignment='center')
            self.assertEqual(display._texts['top'][3], 'center')
            until(lambda: 'top' not in display._texts)
            display.set_text('top', 'persistent', duration=0, alignment='right')
            time.sleep(.06)
            self.assertIn('top', display._texts)
            self.assertEqual(display._texts['top'][3], 'right')
        finally:
            display.close()

    def test_clear_text_removes_one_or_all_regions(self):
        backend = FakeDisplay(None)
        display = Display(display_factory=lambda _: backend)
        display.start()
        try:
            display.set_text('top', 'top', duration=0)
            display.set_text('bottom', 'bottom', duration=0)
            display.clear_text('top')
            self.assertNotIn('top', display._texts)
            self.assertIn('bottom', display._texts)
            display.clear_text('all')
            self.assertEqual(display._texts, {})
        finally:
            display.close()

    def test_fullscreen_composes_at_detected_monitor_resolution(self):
        backend = SizedFakeDisplay(None)
        display = Display(display_factory=lambda _: backend)
        display.start()
        try:
            until(lambda: bool(backend.frames))
            self.assertEqual(backend.frames[-1].shape[:2], (720, 1280))
            self.assertEqual(display.get_status()['render_size'], (1280, 720))
        finally:
            display.close()

    def test_layers_expiry_replacement_and_unknown_resource(self):
        backend = FakeDisplay(None)
        display = Display(display_factory=lambda _: backend)
        display.start()
        try:
            display.set_text('bottom', '你好', .05)
            display.set_text('bottom', '新内容', 0)
            time.sleep(.1)
            self.assertIn('bottom', display._texts)
            self.assertEqual(display._texts['bottom'][0], ['新内容'])
            display.set_expression('happy')
            self.assertIn('bottom', display._texts)
            with self.assertRaises(CapabilityError): display.set_expression('absent')
            self.assertEqual(display.get_status()['expression'], 'happy')
            with self.assertRaises(CapabilityError): display.set_text('bottom', '字' * 2001)
            self.assertEqual(display._texts['bottom'][0], ['新内容'])
            display.set_text('bottom', '短暂', .04)
            until(lambda: 'bottom' not in display._texts)
            self.assertTrue(backend.frames)
        finally: display.close()
        self.assertTrue(backend.closed)

    def test_unknown_icon_keeps_existing_layers_and_two_instances_conflict(self):
        display = Display(display_factory=FakeDisplay)
        display.start()
        try:
            other = Display(display_factory=FakeDisplay)
            with self.assertRaises(CapabilityError): other.start()
            with self.assertRaises(CapabilityError): display.set_icon('top_right', 'unknown')
            self.assertTrue(display.get_status()['ready'])
            self.assertEqual(display.get_status()['expression'], 'neutral')
        finally: display.close()

    def test_mpv_backend_loads_video_and_updates_text_without_frame_composition(self):
        from dataclasses import replace
        player = FakePlayer(None)
        config = replace(Display().config, backend="mpv")
        display = Display(config, player_factory=lambda _: player)
        display.start()
        try:
            self.assertEqual(display.get_status()["backend"], "mpv")
            display.set_text("top", "正在聆听", duration=0, alignment="center")
            self.assertIn("正在聆听", player.overlays[-1][0])
            self.assertNotIn("Dialogue:", player.overlays[-1][0])
            display.set_expression("happy")
            self.assertTrue(str(player.loaded[-1]).endswith("happy.mp4"))
            display.set_text("bottom", "短暂", duration=.04)
            until(lambda: "bottom" not in display._texts)
            until(lambda: "短暂" not in player.overlays[-1][0])
        finally:
            display.close()
        self.assertTrue(player.closed)


class LockTests(unittest.TestCase):
    def test_other_process_cannot_acquire_same_resource(self):
        lock = DeviceLock('test:cross-process')
        lock.acquire()
        try:
            script = "from capabilities._support import DeviceLock; DeviceLock('test:cross-process').acquire()"
            import os
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
            result = subprocess.run([sys.executable, '-c', script], env=env, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'already owned', result.stderr)
        finally: lock.release()


if __name__ == '__main__': unittest.main()
