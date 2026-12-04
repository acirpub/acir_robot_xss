#!/usr/bin/env bash
set -euo pipefail

STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/acir_robot_xss/ros2"
PID_FILE="$STATE_DIR/robot_launch.pid"

notify() {
    if command -v notify-send >/dev/null 2>&1; then
        notify-send "小算算 ROS 2" "$1" >/dev/null 2>&1 || true
    fi
}

if [[ ! -s "$PID_FILE" ]]; then
    notify "ROS 2 节点未运行"
    printf 'ROS 2 nodes are not running.\n'
    exit 0
fi

launch_pid="$(cat "$PID_FILE")"
if [[ ! "$launch_pid" =~ ^[0-9]+$ ]] || ! kill -0 "$launch_pid" 2>/dev/null; then
    rm -f "$PID_FILE"
    notify "ROS 2 节点未运行，已清理旧状态"
    printf 'Removed stale ROS 2 PID file.\n'
    exit 0
fi

# The launch process is the session/process-group leader created by setsid.
# Signal the whole group so its child nodes do not remain in the background.
kill -TERM -- "-$launch_pid" 2>/dev/null || kill -TERM "$launch_pid" 2>/dev/null || true

for _ in {1..10}; do
    if ! kill -0 "$launch_pid" 2>/dev/null; then
        rm -f "$PID_FILE"
        notify "ROS 2 节点已关闭"
        printf 'ROS 2 nodes stopped.\n'
        exit 0
    fi
    sleep 1
done

kill -KILL -- "-$launch_pid" 2>/dev/null || kill -KILL "$launch_pid" 2>/dev/null || true
rm -f "$PID_FILE"
notify "ROS 2 节点已强制关闭"
printf 'ROS 2 nodes were force-stopped after timeout.\n'
