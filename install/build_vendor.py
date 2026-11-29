"""Capture the verified installed TTS source for internal deployment."""
from pathlib import Path
import shutil
import importlib.metadata as metadata

base=Path(__file__).resolve().parent/'vendor/easy_tts_server'
base.mkdir(parents=True,exist_ok=True)
distribution=metadata.distribution('easy-tts-server')
source=Path(distribution.locate_file('easy_tts_server'))
shutil.copytree(source,base/'easy_tts_server',ignore=shutil.ignore_patterns('__pycache__','*.pyc'),dirs_exist_ok=True)
(base/'pyproject.toml').write_text('''[build-system]
requires=["setuptools>=68", "wheel"]
build-backend="setuptools.build_meta"
[project]
name="easy-tts-server"
version="0.1.0"
description="Robot120 verified Easy TTS source snapshot for internal deployment"
requires-python=">=3.10"
dependencies=["numpy", "torch", "kokoro==0.9.4", "misaki[zh]==0.9.4", "spacy>=3.7", "markdown", "beautifulsoup4"]
[tool.setuptools.packages.find]
include=["easy_tts_server*"]
''',encoding='utf-8')
(base/'ORIGIN.txt').write_text('Source snapshot from robot120 installed easy-tts-server 0.1.0. Source unchanged; dependency metadata limited to runtime imports. Not an upstream release. Redistribution license requires confirmation.\n'+str(distribution.metadata),encoding='utf-8')
for item in distribution.files or []:
    if any(word in str(item).upper() for word in ('LICENSE','COPYING','NOTICE')):
        path=distribution.locate_file(item)
        if path.is_file():shutil.copy2(path,base/path.name)
