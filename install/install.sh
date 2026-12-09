#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then echo 'Validated installer requires Linux x86_64' >&2; exit 1; fi
MODE="${1:-cuda}"
export PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
case "$MODE" in cuda) TORCH_INDEX="${XSS_TORCH_INDEX_URL:-$PIP_INDEX_URL}";; cpu) TORCH_INDEX="${XSS_TORCH_INDEX_URL:-https://download.pytorch.org/whl/cpu}";; *) echo 'Usage: bash install/install.sh [cuda|cpu]' >&2; exit 2;; esac
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1
CONDA_EXE="${XSS_CONDA_EXE:-${CONDA_EXE:-}}"
if [[ ! -x "$CONDA_EXE" ]]; then
  CONDA_EXE="$(type -P conda || true)"
fi
if [[ ! -x "$CONDA_EXE" ]]; then
  for candidate in "$HOME/miniforge3/bin/conda" "$HOME/miniconda3/bin/conda" "$HOME/anaconda3/bin/conda"; do
    if [[ -x "$candidate" ]]; then CONDA_EXE="$candidate"; break; fi
  done
fi
if [[ ! -x "$CONDA_EXE" ]]; then echo 'Conda not found; set XSS_CONDA_EXE' >&2; exit 1; fi
CONDA_BASE="$("$CONDA_EXE" info --base)"
ENV_NAME="${XSS_ENV_NAME:-acir_robot_xss}"
if [[ ! "$ENV_NAME" =~ ^[A-Za-z0-9_-]+$ ]]; then echo 'Invalid environment name' >&2; exit 1; fi
ENV_DIR="$(realpath -m -- "${XSS_ENV_DIR:-$CONDA_BASE/envs/$ENV_NAME}")"
if [[ "$ENV_DIR" == "$(realpath -m -- "$CONDA_BASE")" || "${ENV_DIR##*/}" == robot_sys ]]; then
  echo 'Refusing to modify base/robot_sys' >&2; exit 1
fi
if [[ -e "$ENV_DIR" && ! -f "$ENV_DIR/.acir-xss-installer" ]]; then
  echo "Refusing an existing unmanaged environment: $ENV_DIR; choose a new XSS_ENV_NAME/XSS_ENV_DIR" >&2; exit 1
fi
if [[ ! -x "$ENV_DIR/bin/python" ]]; then
  CHANNEL="${XSS_CONDA_CHANNEL:-https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge}"
  CONDA_ARGS=()
  if [[ "${XSS_CONDA_OFFLINE:-0}" == 1 ]]; then CONDA_ARGS+=(--offline); fi
  if [[ -f "$ROOT/install/conda-linux-64.explicit.txt" && -z "${XSS_CONDA_CHANNEL:-}" ]]; then
    "$CONDA_EXE" create --yes --prefix "$ENV_DIR" "${CONDA_ARGS[@]}" --file "$ROOT/install/conda-linux-64.explicit.txt"
  else
    "$CONDA_EXE" create --yes --prefix "$ENV_DIR" --override-channels -c "$CHANNEL" "${CONDA_ARGS[@]}" python=3.12 pip
  fi
  touch "$ENV_DIR/.acir-xss-installer"
fi
P="$ENV_DIR/bin/python"
"$P" - <<'PY'
import ctypes, shutil, sys
assert sys.version_info[:2] == (3,12), 'Validated installer requires Python 3.12'
for name in ('libportaudio.so.2','libsndfile.so.1','libGL.so.1','libglib-2.0.so.0'):
    ctypes.CDLL(name)
assert shutil.which('xrandr'), 'Install x11-xserver-utils'
assert shutil.which('mpv'), 'Install mpv for the low-CPU expression display backend'
PY
"$P" -m pip install 'pip==25.1.1' 'setuptools==80.9.0' 'wheel==0.45.1'
"$P" -m pip install 'torch==2.7.1' 'torchaudio==2.7.1' --index-url "$TORCH_INDEX"
REQ="$ROOT/install/requirements.in"
if [[ "$MODE" == cuda && -f "$ROOT/install/requirements.lock.txt" ]]; then REQ="$ROOT/install/requirements.lock.txt"; fi
"$P" -m pip install -r "$REQ"
"$P" -m pip install --no-deps "$ROOT"/install/wheels/easy_tts_server-*.whl
"$P" -m pip install --no-deps --no-build-isolation -e "$ROOT"
"$P" -m pip check
"$P" "$ROOT/install/verify_environment.py" --device "$MODE"
echo "Installation verified. Python: $P"
echo "Conda environment: $ENV_NAME ($ENV_DIR)"
printf 'Activate with:\n  source "%s/etc/profile.d/conda.sh"\n  conda activate %s\n' "$CONDA_BASE" "$ENV_NAME"
