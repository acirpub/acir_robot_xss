#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$ROOT/tools/runtime.sh"
xss_resolve_runtime "$ROOT"
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1
if [[ -f "$ROOT/inference_device" && "$(<"$ROOT/inference_device")" == cpu ]]; then
    export CUDA_VISIBLE_DEVICES=""
fi
exec "$CONDA_PYTHON" "$@"
