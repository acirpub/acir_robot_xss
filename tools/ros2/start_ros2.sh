#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${ACIR_ROBOT_XSS_HOME:-$HOME/acir_robot_xss}"
CONDA_HOME="${ACIR_ROBOT_XSS_CONDA_HOME:-$HOME/miniconda3}"
ROS_DISTRO_NAME="${ACIR_ROBOT_XSS_ROS_DISTRO:-jazzy}"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/acir_robot_xss/ros2"
PID_FILE="$STATE_DIR/robot_launch.pid"
LOG_FILE="$STATE_DIR/robot_launch.log"

notify() {
    if command -v notify-send >/dev/null 2>&1; then
        notify-send "小算算 ROS 2" "$1" >/dev/null 2>&1 || true
    fi
}

mkdir -p "$STATE_DIR"

if [[ -s "$PID_FILE" ]]; then
    old_pid="$(cat "$PID_FILE")"
    if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
        notify "ROS 2 节点已经在运行（PID $old_pid）"
        printf 'ROS 2 nodes are already running (PID %s).\n' "$old_pid"
        exit 0
    fi
    rm -f "$PID_FILE"
fi

CONDA_SH="$CONDA_HOME/etc/profile.d/conda.sh"
ROS_SETUP="/opt/ros/$ROS_DISTRO_NAME/setup.bash"
WORKSPACE_SETUP="$PROJECT_DIR/ros2_ws/install/setup.bash"

for required in "$CONDA_SH" "$ROS_SETUP" "$WORKSPACE_SETUP"; do
    if [[ ! -r "$required" ]]; then
        notify "启动失败：缺少 $required"
        printf 'Missing required file: %s\n' "$required" >&2
        exit 1
    fi
done

# Start the complete launch tree in a new session/process group so the stop
# script can terminate every ROS node without touching unrelated processes.
nohup setsid bash -c '
    set -e
    source "$1"
    conda activate acir_robot_xss
    source "$2"
    source "$3"
    cd "$4"
    exec ros2 launch acir_robot_xss_ros2 robot.launch.py
' bash "$CONDA_SH" "$ROS_SETUP" "$WORKSPACE_SETUP" "$PROJECT_DIR" \
    >>"$LOG_FILE" 2>&1 </dev/null &

launch_pid=$!
printf '%s\n' "$launch_pid" >"$PID_FILE"

sleep 2
if ! kill -0 "$launch_pid" 2>/dev/null; then
    rm -f "$PID_FILE"
    notify "启动失败，请查看 $LOG_FILE"
    printf 'ROS 2 launch exited during startup. See %s\n' "$LOG_FILE" >&2
    exit 1
fi

notify "ROS 2 节点已启动"
printf 'ROS 2 nodes started (PID %s). Log: %s\n' "$launch_pid" "$LOG_FILE"
