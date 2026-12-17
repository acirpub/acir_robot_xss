"""Explicit robot120 commissioning: configured joints, one at a time; no origin writes."""
from pathlib import Path
from dataclasses import replace
import json
import math
import os
import threading
import time
import logging
import argparse
import sys
from acir_robot_xss.capabilities import (Audio, AudioConfig, Vision, VisionConfig,
                                         Display, DisplayConfig, Motion,
                                         MotionConfig)
from acir_robot_xss.capabilities._support import config_path
from acir_robot_xss.intelligence import Speech, SpeechConfig

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT/'test_results'
OUT.mkdir(exist_ok=True)
if (OUT/'original_state.json').is_file():
    saved_gui=json.loads((OUT/'original_state.json').read_text()).get('gui',{})
    os.environ.update({k:v for k,v in saved_gui.items() if k in {'DISPLAY','XAUTHORITY','XDG_RUNTIME_DIR','XDG_SESSION_TYPE'}})
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',MODELSCOPE_OFFLINE='1')
report = {}
_speaker = None
TEST_PROMPTS = {
    'servo_initialization': '程序启动，先将头部和手臂的全部舵机依次恢复到逻辑零位，请注意安全。',
    'vision': '接下来测试相机，将采集并保存摄像头图像。',
    'display': '接下来测试屏幕，将显示表情和文字，并检查文字自动清除。',
    'motion': '接下来测试运动功能，各个关节将依次运动并返回原位，请留出运动空间。',
    'asr': '接下来测试麦克风和语音识别。提示音结束后，请现场人员对着机器人说一句话。',
    'tts': '接下来测试语音播报，请留意是否能够清楚听到声音。',
}
AUTOMATIC_RESULT_TESTS = {'vision', 'asr'}
MOTION_OPTIONS = dict(names=None, delta_deg=30, arm_delta_deg=30, speed_deg=None,
                      head_speed_deg=50, arm_speed_deg=80, pause=2, timeout=8)
ASR_OPTIONS = dict(timeout=20)

def get_speaker():
    global _speaker
    if _speaker is None:
        from tools.commissioning.speech import SpeechPrompter
        _speaker = SpeechPrompter(ROOT)
    return _speaker

def announce(text):
    return get_speaker().say(text)

def close_speaker():
    global _speaker
    if _speaker is not None:
        _speaker.close(); _speaker = None

def json_value(value):
    if value is None or isinstance(value,(str,int,bool)): return value
    if isinstance(value,float): return value if math.isfinite(value) else None
    if isinstance(value,dict): return {k:json_value(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)): return [json_value(v) for v in value]
    if hasattr(value,'__dict__'): return json_value(value.__dict__)
    raise TypeError(f'Unsupported report value: {type(value).__name__}')

def motion_checkpoint(stage, value):
    def clean(v):
        if v is None or isinstance(v,(str,int,bool)): return v
        if hasattr(v, '__dict__'): return clean(v.__dict__)
        if isinstance(v, dict): return {k: clean(x) for k,x in v.items()}
        if isinstance(v, (list, tuple)): return [clean(x) for x in v]
        if isinstance(v, float) and not math.isfinite(v): return None
        return v
    entry={'time':time.time(),'stage':stage,'value':clean(value)}
    with (OUT/'motion_trace.jsonl').open('a',encoding='utf-8') as f:
        f.write(json.dumps(entry,ensure_ascii=False,allow_nan=False)+'\n')
    print('MOTION_CHECKPOINT',json.dumps(entry,ensure_ascii=False),flush=True)


def ensure_no_legacy_owners():
    """Legacy robot processes do not participate in the new cooperative locks."""
    if not Path('/proc').is_dir():
        return
    for process in Path('/proc').iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            argv = (process/'cmdline').read_bytes().split(b'\0')
        except (OSError, PermissionError):
            continue
        if argv and 'python' in Path(argv[0].decode(errors='replace')).name:
            command = b' '.join(argv).decode(errors='replace')
            if any(name in command for name in ('talkrobot.main', 'move_node.py', 'expression_server.py')):
                raise RuntimeError(f'Legacy robot owns hardware; stop it before testing: PID {process.name}')


def save():
    (OUT/'hardware_report.json').write_text(json.dumps(json_value(report),indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')


def run(name, operation):
    print('START',name,flush=True)
    start=time.monotonic()
    try:
        announce(TEST_PROMPTS.get(name,'接下来进行'+name+'测试。'))
        report[name]={'success':True,'result':operation(),'seconds':time.monotonic()-start}
    except Exception as exc:
        import traceback
        traceback.print_exc()
        from tools.commissioning.speech import AnnouncementError
        report[name]={'success':False,'error':str(exc),'seconds':time.monotonic()-start,
                      'announcement_failed':isinstance(exc,AnnouncementError)}
    if name in AUTOMATIC_RESULT_TESTS and not report[name].get('announcement_failed'):
        if report[name]['success']:
            if name == 'asr':
                message='语音识别测试成功，识别结果是：'+report[name]['result']['text']
            else:
                message='相机测试成功，已正常采集图像。'
        else:
            message=('语音识别测试失败，请检查测试日志。' if name == 'asr'
                     else '相机测试失败，请检查摄像头连接和测试日志。')
        try:
            announce(message)
            report[name]['result_announced']=True
        except Exception as exc:
            report[name]['result_announced']=False
            report[name]['result_announcement_error']=str(exc)
            report[name]['announcement_failed']=True
            report[name]['success']=False
    elif name == 'tts' and report[name]['success']:
        try:
            announce('语音播报测试已完成，请现场人员确认声音是否清晰、完整。')
            report[name]['observation_prompt_announced']=True
        except Exception as exc:
            report[name]['observation_prompt_announced']=False
            report[name]['observation_prompt_error']=str(exc)
            report[name]['announcement_failed']=True
            report[name]['success']=False
    save(); print('RESULT',name,json.dumps(json_value(report[name]),ensure_ascii=False,allow_nan=False),flush=True)


def camera_test():
    vision=Vision(VisionConfig.from_yaml(config_path('vision')))
    frames=[]
    with vision:
        sub=vision.subscribe_frames(frames.append)
        deadline=time.monotonic()+15
        while len(frames)<30 and time.monotonic()<deadline:time.sleep(.1)
        if len(frames)<5:raise RuntimeError('Vision did not deliver sufficient new frames')
        import cv2
        cv2.imwrite(str(OUT/'camera_frame.jpg'),frames[-1].image)
        status=vision.get_status()
        sub.close()
        return {'frames':len(frames),'status':status,'sample_shape':list(frames[-1].image.shape)}


def screen_test():
    display=Display(DisplayConfig.from_yaml(config_path('display')))
    with display:
        display.set_expression('happy')
        display.set_text('top','能力模块真机测试',0)
        display.set_text('bottom','文字将在三秒后清除',3)
        time.sleep(4)
        if 'bottom' in display._texts:raise RuntimeError('Timed text not cleared')
        status=display.get_status()
        return {'status':status,'bottom_auto_cleared':True,'output':'DP-0'}


def servo_initialization():
    from tools.commissioning.motion_sequence import initialize_all_homes
    config=MotionConfig.from_yaml(config_path('motion'))
    with Motion(config) as motion:
        return initialize_all_homes(
            motion, config, checkpoint=motion_checkpoint,
            head_speed_deg=MOTION_OPTIONS['head_speed_deg'],
            arm_speed_deg=MOTION_OPTIONS['arm_speed_deg'],
            timeout=MOTION_OPTIONS['timeout'],
        )


def motion_test():
    from tools.commissioning.motion_sequence import run_joint_sequence
    config=MotionConfig.from_yaml(config_path('motion'))
    partial={'stage':'starting'}
    def checkpoint(stage,value):
        motion_checkpoint(stage,value)
        partial.update(stage=stage,value=json_value(value))
        (OUT/'motion_joint_report.json').write_text(json.dumps(partial,indent=2,ensure_ascii=False,allow_nan=False))
    with Motion(config) as motion:
        result=run_joint_sequence(
            motion, config, checkpoint=checkpoint, announce=announce,
            verify_position=False, enforce_start_limit=False, **MOTION_OPTIONS
        )
    (OUT/'motion_joint_report.json').write_text(json.dumps(json_value(result),indent=2,ensure_ascii=False,allow_nan=False))
    if not result['success']:
        raise RuntimeError('Joint sequence aborted; inspect test_results/motion_joint_report.json')
    return result


def asr_test():
    audio_config=AudioConfig.from_yaml(config_path('audio'))
    speech_config=replace(
        SpeechConfig.from_yaml(config_path('speech')),
        enable_tts=False,
    )
    received=[]
    done=threading.Event()

    def on_result(result):
        text=str(result.text).strip()
        if text:
            received.append(result)
            done.set()

    audio=Audio(audio_config)
    speech=Speech(audio, speech_config)
    try:
        speech.start()
        subscription=speech.subscribe_asr(on_result)
        try:
            print(
                f'请现在说一句话，最多等待 {ASR_OPTIONS["timeout"]:g} 秒。',
                flush=True,
            )
            if not done.wait(ASR_OPTIONS['timeout']):
                status=speech.get_status()
                raise TimeoutError(
                    '在限定时间内没有收到有效语音识别结果；'
                    f'ASR状态={status["asr_state"]}，'
                    f'音频状态={status["input_status"] or "无异常信息"}'
                )
            result=received[0]
            status=speech.get_status()
            return {
                'text':result.text,
                'utterance_id':result.utterance_id,
                'timeout_seconds':ASR_OPTIONS['timeout'],
                'audio':audio.get_status(),
                'speech':status,
            }
        finally:
            subscription.close()
    finally:
        speech.close()


def tts_test():
    # Reuse the prompt engine; do not load a second GPU TTS model.
    result=get_speaker().say('您好，这是小算算新能力模块的语音测试。',wav_path=OUT/'tts_test.wav')
    result['model']='Kokoro-82M-v1.1-zh'
    return result


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(name)s %(message)s')
    parser=argparse.ArgumentParser(description='Explicit robot120 hardware commissioning; stop the old robot first')
    parser.add_argument('--only',choices=['vision','display','motion','asr','tts'],nargs='+')
    parser.add_argument('--joints',nargs='+',help='Optional configured joint names; default tests all configured joints')
    parser.add_argument('--delta-deg',type=float,default=30,help='Head excursion in degrees, >tolerance and <=30 (default 30)')
    parser.add_argument('--arm-delta-deg',type=float,default=30,help='Arm excursion in degrees, >tolerance and <=30 (default 30)')
    parser.add_argument('--head-speed-deg',type=float,default=50,help='Head speed in degrees/sec, 1..50 (default 50)')
    parser.add_argument('--arm-speed-deg',type=float,default=80,help='Arm speed in degrees/sec, 1..80 (default 80)')
    parser.add_argument('--speed-deg',type=float,default=None,help='Optional common speed override; also constrained by head/arm limits')
    parser.add_argument('--pause',type=float,default=2,help='Seconds to observe after outward/return moves')
    parser.add_argument('--asr-timeout',type=float,default=20,
                        help='Seconds to wait for one live microphone ASR result (default 20)')
    args=parser.parse_args()
    MOTION_OPTIONS.update(names=args.joints,delta_deg=args.delta_deg,arm_delta_deg=args.arm_delta_deg,
                          speed_deg=args.speed_deg,head_speed_deg=args.head_speed_deg,
                          arm_speed_deg=args.arm_speed_deg,pause=args.pause)
    if not math.isfinite(args.asr_timeout) or args.asr_timeout <= 0:
        parser.error('--asr-timeout must be a positive finite number')
    ASR_OPTIONS['timeout']=args.asr_timeout
    ensure_no_legacy_owners()
    try:
        run('servo_initialization',servo_initialization)
        if report['servo_initialization']['success']:
            for name,operation in [('vision',camera_test),('display',screen_test),('motion',motion_test),('asr',asr_test),('tts',tts_test)]:
                if args.only and name not in args.only:continue
                run(name,operation)
                if report[name].get('announcement_failed'):break
    finally:
        close_speaker()
    print('HARDWARE_TEST_FINISHED',flush=True)
    sys.exit(0 if all(item['success'] for item in report.values()) else 1)
