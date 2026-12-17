#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
source "$ROOT/tools/runtime.sh"
xss_resolve_runtime "$ROOT"
ROS_SETUP="/opt/ros/$ROS_DISTRO_NAME/setup.bash"
WORKSPACE_SETUP="$ROOT/ros2_ws/install/setup.bash"
PROGRAM="$ROOT/examples/dialogue_robot/ros2_dialogue_robot.py"
ROS_CONFIG="${ACIR_ROBOT_XSS_ROS2_CONFIG:-${ACIR_ROBOT_XSS_CONFIG_DIR:-$ROOT/configs}/ros2/config.yaml}"

for required in "$CONDA_SH" "$ROS_SETUP" "$WORKSPACE_SETUP" "$PROGRAM" "$ROS_CONFIG"; do
    if [[ ! -r "$required" ]]; then
        printf 'Missing required file: %s\n' "$required" >&2
        exit 1
    fi
done

# Activate the application environment first, then append the ROS 2 Python and
# generated-interface paths. run_python.sh intentionally clears PYTHONPATH and
# therefore must not be used for this ROS 2 client example.
set +u
source "$CONDA_SH"
conda activate "$ENV_DIR"
source "$ROS_SETUP"
source "$WORKSPACE_SETUP"
set -u

unset PYTHONHOME
export PYTHONNOUSERSITE=1

# The checked-in ROS configuration is authoritative for this example.
mapfile -t ROS_VALUES < <("$CONDA_PYTHON" - "$ROS_CONFIG" <<'PY'
import sys
import yaml

data = (yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}).get("ros2", {})
print(int(data.get("domain_id", 0)))
print(str(data.get("rmw_implementation", "")).strip())
PY
)
export ROS_DOMAIN_ID="${ROS_VALUES[0]}"
if [[ -n "${ROS_VALUES[1]:-}" ]]; then
    export RMW_IMPLEMENTATION="${ROS_VALUES[1]}"
else
    unset RMW_IMPLEMENTATION
fi

"$CONDA_PYTHON" -c 'import rclpy; from acir_robot_xss_interfaces import action, msg, srv' \
    || {
        printf 'ROS 2 Python imports failed after loading %s and %s\n' \
            "$ROS_SETUP" "$WORKSPACE_SETUP" >&2
        exit 1
    }

if [[ "${1:-}" == --check-env ]]; then
    printf 'Python: %s\nROS: %s\nDomain: %s\nRMW: %s\nROS imports OK\n' \
        "$CONDA_PYTHON" "$ROS_DISTRO_NAME" "$ROS_DOMAIN_ID" "${RMW_IMPLEMENTATION:-default}"
    exit 0
fi

if [[ -z "${LLM_API_KEY:-}" ]]; then
    printf 'LLM_API_KEY is not set. Export it in the current shell before running this example.\n' >&2
    exit 1
fi

exec "$CONDA_PYTHON" "$PROGRAM" "$@"
