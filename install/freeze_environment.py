"""Run only after verification; pin resolved dependencies without machine-local paths."""
import importlib.metadata as metadata
from pathlib import Path

excluded={'acir-robot-xss-capabilities','easy-tts-server','torch','torchaudio','pip','setuptools','wheel'}
rows=[]
for distribution in metadata.distributions():
    name=distribution.metadata['Name']
    if name.lower().replace('_','-') not in excluded:
        rows.append(f'{name}=={distribution.version}')
path=Path(__file__).resolve().parent/'requirements.lock.txt'
path.write_text('# Validated Ubuntu 24.04 / Python 3.12 / CUDA 12.6 dependencies.\n'
                '# torch/torchaudio 2.7.1 and local TTS wheel are installed separately.\n'
                +'\n'.join(sorted(set(rows),key=str.lower))+'\n',encoding='utf-8')
print(path)
