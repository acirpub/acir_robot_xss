"""Offline, non-actuating verification. Never opens vision, microphone, serial or playback."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import site
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', MODELSCOPE_OFFLINE='1', PYTHONNOUSERSITE='1')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--device',choices=['cuda','cpu'],default='cuda')
    args=parser.parse_args()
    import numpy as np
    import torch
    import cv2, serial, sounddevice
    import onnxruntime as ort
    from acir_robot_xss.capabilities import Vision, Display, Motion
    from acir_robot_xss.intelligence import Speech, SpeechConfig
    from acir_robot_xss.intelligence.speech.asr.paraformer import Paraformer
    from acir_robot_xss.intelligence.speech.vad.detector import Silero
    from acir_robot_xss.intelligence.speech.tts.easy_tts import EasyTTS
    from acir_robot_xss.intelligence.speech.text_normalizer import normalize
    from acir_robot_xss.intelligence.perception.vision.face_detection import YuNetONNXDetector
    assert not site.ENABLE_USER_SITE, 'User site packages must be disabled'
    foreign=[p for p in sys.path if 'site-packages' in p and not Path(p).resolve().is_relative_to(Path(sys.prefix).resolve())]
    assert not foreign, f'Foreign site-packages: {foreign}'
    if args.device=='cuda':
        assert torch.cuda.is_available(), 'CUDA unavailable'
        assert torch.version.cuda=='12.6', f'Expected CUDA 12.6 wheel, got {torch.version.cuda}'
        assert 'CUDAExecutionProvider' in ort.get_available_providers(), 'ONNX Runtime CUDA provider unavailable'
    report=dict(python=sys.version,prefix=sys.prefix,sys_path=sys.path,cuda=torch.version.cuda,
                gpu=torch.cuda.get_device_name() if torch.cuda.is_available() else None,
                onnx_providers=ort.get_available_providers(),hardware_opened=False)
    manifest=ROOT/'src/models_manifest.json'
    manifest_data=json.loads(manifest.read_text(encoding='utf-8'))
    assert manifest_data.get('schema_version')==1, 'Unsupported model manifest schema'
    models=manifest_data.get('models')
    assert isinstance(models,list) and models, 'Model manifest contains no models'
    model_ids=set(); file_paths=set(); verified=0; optional_missing=[]
    source_root=manifest.parent.resolve()
    for model in models:
        model_id=model.get('id')
        assert isinstance(model_id,str) and model_id and model_id not in model_ids, f'Invalid/duplicate model id: {model_id!r}'
        model_ids.add(model_id)
        assert isinstance(model.get('capability'),str) and model['capability'], f'Missing capability: {model_id}'
        assert isinstance(model.get('role'),str) and model['role'], f'Missing role: {model_id}'
        assert type(model.get('required')) is bool, f'Missing required flag: {model_id}'
        files=model.get('files')
        assert isinstance(files,list) and files, f'Model contains no files: {model_id}'
        resolved=[]
        for entry in files:
            relative=entry.get('path')
            assert isinstance(relative,str) and relative and relative not in file_paths, f'Invalid/duplicate model path: {relative!r}'
            file_paths.add(relative)
            path=(source_root/relative).resolve()
            assert path.is_relative_to(source_root), f'Model path escapes src: {relative}'
            resolved.append((entry,path))
        missing=[str(path) for _entry,path in resolved if not path.is_file()]
        if missing:
            if model['required'] or len(missing)!=len(resolved):
                raise AssertionError(f'Model files missing for {model_id}: {missing}')
            optional_missing.append(model_id)
            continue
        for entry,path in resolved:
            assert path.stat().st_size==entry['size'], f'Model size mismatch: {path}'
            digest=hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda:stream.read(4*1024*1024),b''):digest.update(block)
            assert digest.hexdigest()==entry['sha256'], f'Model hash mismatch: {path}'
            verified+=1
    report['verified_models']=len(models)-len(optional_missing)
    report['verified_model_files']=verified
    report['optional_models_not_installed']=optional_missing
    face_detector=YuNetONNXDetector(require_gpu=args.device=='cuda',
                                    providers=('CUDAExecutionProvider','CPUExecutionProvider'))
    assert face_detector.detect(np.zeros((480,640,3),dtype=np.uint8))==(), 'Blank image produced a face'
    report['face_detector']=dict(model=str(face_detector.model_file),providers=face_detector.providers)
    start=time.monotonic()
    engine=Paraformer(ROOT/'configs/intelligence/speech/asr.yaml')
    try:
        with wave.open(str(ROOT/'src/intelligence/speech/asr/models/paraformer/example/asr_example.wav'),'rb') as f:
            rate=f.getframerate(); audio=np.frombuffer(f.readframes(f.getnframes()),np.int16).astype(np.float32)/32768
        text=engine.recognize(audio)
        assert text, 'ASR returned no text'
        report['asr']=dict(text=text,seconds=time.monotonic()-start,device=str(engine.engine.device))
    finally:engine.close()
    vad=Silero(ROOT/'configs/intelligence/speech/vad.yaml')
    try:report['vad_detected_speech']=vad.speech(audio,rate)
    finally:vad.close()
    speech_config=SpeechConfig.from_yaml(ROOT/'configs/intelligence/speech/config.yaml')
    tts=EasyTTS(speech_config.tts_config, voice=speech_config.voice,
                voices=speech_config.voices)
    try:
        samples,sr=tts.synthesize(normalize('您好，这是独立环境测试。今天十点二摄氏度。'),'zf_001')
        assert len(samples)>0 and np.isfinite(samples).all()
        output=ROOT/'test_results/standalone_tts.wav'; output.parent.mkdir(exist_ok=True)
        with wave.open(str(output),'wb') as f:
            f.setnchannels(1);f.setsampwidth(2);f.setframerate(sr)
            f.writeframes((np.clip(samples,-1,1)*32767).astype(np.int16).tobytes())
        report['tts']=dict(seconds=len(samples)/sr,peak=float(np.max(np.abs(samples))),wav=str(output))
    finally:tts.close()
    output=ROOT/'test_results/standalone_environment.json'
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
