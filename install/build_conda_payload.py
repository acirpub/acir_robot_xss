"""Pack the validated environment without changing it; audit bootstrap metadata drift."""
import argparse
import json
from pathlib import Path
import conda_pack

parser=argparse.ArgumentParser()
parser.add_argument('prefix',type=Path)
parser.add_argument('output',type=Path)
args=parser.parse_args()
allowed={'pip','setuptools','wheel'}
audit=[]
for metadata in (args.prefix/'conda-meta').glob('*.json'):
    data=json.loads(metadata.read_text())
    missing=[name for name in data.get('files',[]) if not (args.prefix/name).exists() and not (args.prefix/name).is_symlink()]
    # Bytecode caches are deliberately removed before packaging.  Conda may
    # list them as package files, but their absence is harmless because Python
    # recreates them on demand.
    missing=[name for name in missing if not (name.endswith(('.pyc','.pyo')) or '/__pycache__/' in name)]
    if missing:
        if data['name'] not in allowed:raise RuntimeError(f'Unexpected missing conda files: {metadata}: {missing}')
        audit.append(dict(package=data['name'],conda_version=data['version'],missing=missing))
args.output.parent.mkdir(parents=True,exist_ok=True)
args.output.with_suffix('.audit.json').write_text(json.dumps(audit,indent=2),encoding='utf-8')
env=conda_pack.CondaEnv.from_prefix(str(args.prefix),ignore_editable_packages=True,ignore_missing_files=True)
for pattern in ('*/__pycache__/*','*.pyc','*.pyo',
                'lib/python3.12/site-packages/__editable__*',
                'lib/python3.12/site-packages/acir_robot_xss_capabilities-*.dist-info/*',
                'conda-meta/pip-*.json','conda-meta/setuptools-*.json','conda-meta/wheel-*.json',
                '.acir-xss-installer'):
    env=env.exclude(pattern)
env.pack(output=str(args.output),format='tar.gz',compress_level=1,n_threads=2)
