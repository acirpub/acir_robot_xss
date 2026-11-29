import importlib.util
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from capabilities import JointConfig,MotionConfig,JointTarget
from capabilities.types import Code,Result
spec=importlib.util.spec_from_file_location('motion_sequence',ROOT/'tools/commissioning/motion_sequence.py')
sequence=importlib.util.module_from_spec(spec);spec.loader.exec_module(sequence)


class Completed:
    def __init__(self,result):self.result=result
    def wait(self,_):return self.result
    def cancel(self):pass


class FakeMotion:
    def __init__(self,config,fail_at=None):
        self.positions={j.name:0. for j in config.joints}
        self.calls=[];self.fail_at=fail_at
    def get_status(self):
        return [SimpleNamespace(name=n,position=p,position_valid=True,state='IDLE') for n,p in self.positions.items()]
    def move(self,targets,timeout):
        if len(targets)!=1:raise AssertionError('Only one joint may move at a time')
        target=targets[0];self.calls.append(target)
        if len(self.calls)==self.fail_at:return Completed(Result(Code.TIMEOUT,'simulated timeout'))
        self.positions[target.name]=target.position
        return Completed(Result())
    def set_positions(self,targets):
        if len(targets)!=1:raise AssertionError('Only one joint may move at a time')
        target=targets[0];self.calls.append(target);self.positions[target.name]=target.position
        return Result()
    def stop(self,names):return Result()


class SequenceTests(unittest.TestCase):
    def test_initialization_moves_every_joint_to_configured_home(self):
        config=MotionConfig(joints=(
            JointConfig('head_yaw',102,-1,1,1,home_position=math.radians(5)),
            JointConfig('left_arm_swing',103,-1,1,2,home_position=math.radians(-10)),
        ))
        motion=FakeMotion(config)
        motion.positions={'head_yaw':math.radians(20),'left_arm_swing':math.radians(30)}
        result=sequence.initialize_all_homes(
            motion,config,target_factory=JointTarget,emit=lambda *a,**k:None
        )
        self.assertTrue(result['success'])
        self.assertEqual([target.name for target in motion.calls],['head_yaw','left_arm_swing'])
        self.assertAlmostEqual(motion.positions['head_yaw'],math.radians(5))
        self.assertAlmostEqual(motion.positions['left_arm_swing'],math.radians(-10))

    def test_demonstration_accepts_position_error_but_applies_stop(self):
        from unittest.mock import patch
        config=self.config(['head_yaw']);motion=FakeMotion(config)
        motion.set_positions=lambda targets: (motion.calls.extend(targets) or Result())
        stops=[]
        motion.stop=lambda names: (stops.append(names) or Result())
        # Feedback deliberately stays at zero despite the requested 30-degree move.
        clock=iter(range(0,1000,10))
        with patch.object(sequence.time,'monotonic',side_effect=lambda:next(clock)):
            result=self.run_sequence(motion,config,verify_position=False)
        self.assertTrue(result['success'])
        self.assertFalse(result['joints'][0]['position_verified'])
        self.assertEqual(len(stops),2)
        self.assertEqual(len(motion.calls),2)

    def config(self,names=None):
        return MotionConfig(joints=tuple(JointConfig(n,i,0 if n.endswith('point') else -1,2,2)
                                        for i,n in enumerate(names or reversed(sequence.ORDER),101)))
    def run_sequence(self,motion,config,**kwargs):
        return sequence.run_joint_sequence(motion,config,pause=0,target_factory=JointTarget,
                                           emit=lambda *a,**k:None,**kwargs)

    def test_all_joints_are_sequential_with_return_before_next(self):
        config=self.config();motion=FakeMotion(config)
        result=self.run_sequence(motion,config)
        self.assertTrue(result['success'])
        self.assertEqual(result['order'],list(sequence.ORDER))
        self.assertEqual([t.name for t in motion.calls],[n for n in sequence.ORDER for _ in range(2)])
        self.assertTrue(all(t.position==0 for t in motion.calls[1::2]))
        self.assertLess(motion.calls[2].position,0) # pitch first moves up
        self.assertTrue(all(abs(p)<1e-12 for p in motion.positions.values()))
        for target in motion.calls[::2]:
            self.assertAlmostEqual(abs(math.degrees(target.position)),30)
            self.assertAlmostEqual(math.degrees(target.velocity),80 if 'arm_' in target.name else 50)

    def test_only_configured_joints_are_tested(self):
        config=self.config(['head_yaw','head_pitch']);motion=FakeMotion(config)
        result=self.run_sequence(motion,config)
        self.assertEqual(len(result['joints']),2)
        self.assertEqual(len(motion.calls),4)

    def test_failed_return_halts_before_any_other_joint(self):
        config=self.config();motion=FakeMotion(config,fail_at=2)
        result=self.run_sequence(motion,config)
        self.assertFalse(result['success']);self.assertTrue(result['aborted'])
        self.assertEqual(len(motion.calls),2)
        self.assertEqual(len(result['not_tested']),5)

    def test_failed_outbound_attempts_safe_return_then_halts(self):
        config=self.config();motion=FakeMotion(config,fail_at=1)
        result=self.run_sequence(motion,config)
        self.assertFalse(result['success']);self.assertEqual(len(motion.calls),2)
        self.assertEqual(motion.calls[-1].position,0)

    def test_limit_quantization_and_no_room(self):
        config=self.config(['left_arm_point']);motion=FakeMotion(config)
        motion.positions['left_arm_point']=math.radians(-.1)
        result=self.run_sequence(motion,config)
        self.assertTrue(result['success']);self.assertEqual(motion.calls[-1].position,0)
        self.assertAlmostEqual(result['joints'][0]['actual_start_deg'],-.1)
        narrow=JointConfig('head_yaw',102,-.01,.01,1,tolerance=.001)
        with self.assertRaises(ValueError):sequence.choose_positions(narrow,0,math.radians(3))

    def test_start_limit_check_can_be_disabled_for_hardware_demo(self):
        config=self.config(['left_arm_point']);motion=FakeMotion(config)
        motion.positions['left_arm_point']=math.radians(-10)
        result=self.run_sequence(motion,config,enforce_start_limit=False)
        self.assertTrue(result['success'])
        self.assertAlmostEqual(math.degrees(motion.calls[0].position),30)
        self.assertAlmostEqual(motion.calls[1].position,0)

    def test_illegal_parameters_rejected_before_any_command(self):
        config=self.config();motion=FakeMotion(config)
        for kwargs in [{'delta_deg':31},{'delta_deg':1},{'arm_delta_deg':31},{'arm_delta_deg':float('nan')},
                       {'arm_delta_deg':1},{'speed_deg':81},{'head_speed_deg':51},{'arm_speed_deg':81},{'names':['missing']}]:
            with self.assertRaises(ValueError):self.run_sequence(motion,config,**kwargs)
        self.assertEqual(motion.calls,[])

    def test_explicit_subset_preserves_requested_order(self):
        config=self.config();motion=FakeMotion(config)
        result=self.run_sequence(motion,config,names=['right_arm_point','head_pitch'])
        self.assertEqual(result['order'],['right_arm_point','head_pitch'])

    def test_arm_excursion_can_be_reduced_without_affecting_head(self):
        config=self.config();motion=FakeMotion(config)
        self.run_sequence(motion,config,arm_delta_deg=5)
        for target in motion.calls[::2]:
            expected=5 if 'arm_' in target.name else 30
            self.assertAlmostEqual(abs(math.degrees(target.position)),expected)

    def test_arm_30_degrees_respects_actual_joint_limits(self):
        config=self.config(['left_arm_point']);motion=FakeMotion(config)
        # Near the upper limit, use a legal inward excursion, never clip it.
        motion.positions['left_arm_point']=1.9
        result=self.run_sequence(motion,config)
        self.assertTrue(result['success'])
        self.assertAlmostEqual(motion.calls[0].position,1.9-math.radians(30))
        self.assertAlmostEqual(motion.calls[1].position,1.9)

    def test_speed_overrides_and_hardware_speed_limit(self):
        config=self.config();motion=FakeMotion(config)
        result=self.run_sequence(motion,config,head_speed_deg=20,arm_speed_deg=40)
        self.assertTrue(result['success'])
        for target in motion.calls:
            self.assertAlmostEqual(math.degrees(target.velocity),40 if 'arm_' in target.name else 20)
        motion=FakeMotion(config)
        self.run_sequence(motion,config,speed_deg=10)
        self.assertTrue(all(abs(math.degrees(t.velocity)-10)<1e-9 for t in motion.calls))
        limited=MotionConfig(joints=(JointConfig('head_yaw',102,-1,1,math.radians(40)),))
        motion=FakeMotion(limited)
        with self.assertRaises(ValueError):self.run_sequence(motion,limited)
        self.assertEqual(motion.calls,[])


if __name__=='__main__':unittest.main()
