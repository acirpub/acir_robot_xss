#!/usr/bin/env bash
set -euo pipefail

TMUX_SESSION="${ACIR_ROBOT_XSS_ROS2_TMUX_SESSION:-acir_robot_xss_ros2}"
MANAGE_WINDOW="manage"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/acir_robot_xss/ros2"
OLD_PID_FILE="$STATE_DIR/robot_launch.pid"

notify() {
    if command -v notify-send >/dev/null 2>&1; then
        notify-send "小算算 ROS 2" "$1" >/dev/null 2>&1 || true
    fi
}

stop_legacy_launch() {
    [[ -s "$OLD_PID_FILE" ]] || return 1
    local old_pid
    old_pid="$(cat "$OLD_PID_FILE")"
    if [[ ! "$old_pid" =~ ^[0-9]+$ ]] || ! kill -0 "$old_pid" 2>/dev/null; then
        rm -f "$OLD_PID_FILE"
        return 1
    fi

    printf 'Stopping legacy ROS 2 launch process (PID %s).\n' "$old_pid"
    kill -TERM -- "-$old_pid" 2>/dev/null || kill -TERM "$old_pid" 2>/dev/null || true
    for _ in {1..10}; do
        kill -0 "$old_pid" 2>/dev/null || break
        sleep 1
    done
    if kill -0 "$old_pid" 2>/dev/null; then
        kill -KILL -- "-$old_pid" 2>/dev/null || kill -KILL "$old_pid" 2>/dev/null || true
    fi
    rm -f "$OLD_PID_FILE"
    notify "旧版 ROS 2 后台进程已关闭"
    printf 'Legacy ROS 2 nodes stopped.\n'
    return 0
}

if ! command -v tmux >/dev/null 2>&1; then
    if stop_legacy_launch; then
        exit 0
    fi
    notify "关闭失败：未安装 tmux"
    printf 'tmux is not installed; cannot inspect the ROS 2 tmux session.\n' >&2
    exit 1
fi

if ! tmux has-session -t "$TMUX_SESSION" 2>/dev/null; then
    if stop_legacy_launch; then
        exit 0
    fi
    notify "ROS 2 节点未运行"
    printf 'ROS 2 tmux session is not running: %s\n' "$TMUX_SESSION"
    exit 0
fi

mapfile -t NODE_WINDOWS < <(
    tmux list-windows -t "$TMUX_SESSION" -F '#{window_name}' | \
        while IFS= read -r name; do
            [[ "$name" == "$MANAGE_WINDOW" ]] || printf '%s\n' "$name"
        done
)

# Ask every node to stop gracefully. Each window owns one ros2 launch process,
# so Ctrl+C reaches only that node and its child process.
for window in "${NODE_WINDOWS[@]}"; do
    target="$TMUX_SESSION:$window.0"
    pane_dead="$(tmux display-message -p -t "$target" '#{pane_dead}' 2>/dev/null || printf '1')"
    if [[ "$pane_dead" == "0" ]]; then
        tmux send-keys -t "$target" C-c
    fi
done

for _ in {1..15}; do
    running=0
    for window in "${NODE_WINDOWS[@]}"; do
        target="$TMUX_SESSION:$window.0"
        pane_dead="$(tmux display-message -p -t "$target" '#{pane_dead}' 2>/dev/null || printf '1')"
        if [[ "$pane_dead" == "0" ]]; then
            running=$((running + 1))
        fi
    done
    (( running == 0 )) && break
    sleep 1
done

remaining=()
for window in "${NODE_WINDOWS[@]}"; do
    pane_dead="$(tmux display-message -p -t "$TMUX_SESSION:$window.0" '#{pane_dead}' 2>/dev/null || printf '1')"
    if [[ "$pane_dead" == "0" ]]; then
        remaining+=("$window")
    fi
done

if (( ${#remaining[@]} > 0 )); then
    notify "部分节点未在超时前退出，正在强制关闭"
    printf 'Nodes did not stop within 15 seconds: %s\n' "${remaining[*]}" >&2
fi

# This closes dead log windows, any remaining nodes, and the management shell.
tmux kill-session -t "$TMUX_SESSION" 2>/dev/null || true
rm -f "$OLD_PID_FILE"

notify "ROS 2 节点和 tmux 会话已关闭"
printf 'ROS 2 nodes and tmux session stopped: %s\n' "$TMUX_SESSION"
