#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${ACIR_ROBOT_XSS_HOME:-$HOME/acir_robot_xss}"
CONDA_HOME="${ACIR_ROBOT_XSS_CONDA_HOME:-$HOME/miniconda3}"
ROS_DISTRO_NAME="${ACIR_ROBOT_XSS_ROS_DISTRO:-jazzy}"
TMUX_SESSION="${ACIR_ROBOT_XSS_ROS2_TMUX_SESSION:-acir_robot_xss_ros2}"
TMUX_HISTORY_LIMIT="${ACIR_ROBOT_XSS_ROS2_TMUX_HISTORY_LIMIT:-100000}"
MANAGE_WINDOW="manage"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/acir_robot_xss/ros2"
NODE_LOG_DIR="$STATE_DIR/nodes"
OLD_PID_FILE="$STATE_DIR/robot_launch.pid"
LOG_FILE="$STATE_DIR/robot_launch.log"
CONFIG_DIR="${ACIR_ROBOT_XSS_CONFIG_DIR:-$PROJECT_DIR/configs}"
CONFIG_FILE="${ACIR_ROBOT_XSS_ROS2_CONFIG:-$CONFIG_DIR/ros2/config.yaml}"
KNOWN_NODES=(speech vision display motion input robot_state)
FACE_FOLLOW_WINDOW="face_follow"
FACE_FOLLOW_BEHAVIOR_CONFIG="$CONFIG_DIR/intelligence/behavior/face_follow.yaml"
FACE_PERCEPTION_CONFIG="$CONFIG_DIR/intelligence/perception/vision/face_detection.yaml"
FACE_FOLLOW_CONNECT_TIMEOUT="${ACIR_ROBOT_XSS_FACE_FOLLOW_CONNECT_TIMEOUT:-20}"

notify() {
    if command -v notify-send >/dev/null 2>&1; then
        notify-send "小算算 ROS 2" "$1" >/dev/null 2>&1 || true
    fi
}

shell_quote() {
    printf '%q' "$1"
}

load_graphical_environment() {
    local line key value current
    command -v systemctl >/dev/null 2>&1 || return 0
    while IFS= read -r line; do
        [[ "$line" == *=* ]] || continue
        key="${line%%=*}"
        value="${line#*=}"
        case "$key" in
            DISPLAY|XAUTHORITY|WAYLAND_DISPLAY|XDG_RUNTIME_DIR|DBUS_SESSION_BUS_ADDRESS)
                current="${!key:-}"
                if [[ -z "$current" && -n "$value" ]]; then
                    printf -v "$key" '%s' "$value"
                    export "$key"
                fi
                ;;
        esac
    done < <(systemctl --user show-environment 2>/dev/null || true)
}

print_session_help() {
    printf 'Attach:  tmux attach-session -t %s\n' "$TMUX_SESSION"
    printf 'Windows: Ctrl+b, then w\n'
    printf 'Detach:  Ctrl+b, then d\n'
    printf 'Scroll:  mouse wheel; press q to leave copy mode\n'
    printf 'Logs:    %s\n' "$NODE_LOG_DIR"
}

mkdir -p "$STATE_DIR" "$NODE_LOG_DIR"

if ! command -v tmux >/dev/null 2>&1; then
    notify "启动失败：未安装 tmux"
    printf 'tmux is not installed. Install it with: sudo apt install tmux\n' >&2
    exit 1
fi

if tmux has-session -t "$TMUX_SESSION" 2>/dev/null; then
    notify "ROS 2 tmux 会话已经存在"
    printf 'ROS 2 tmux session already exists: %s\n' "$TMUX_SESSION"
    tmux list-windows -t "$TMUX_SESSION" -F '  #{window_index}: #{window_name} (active=#{window_active}, panes=#{window_panes})'
    print_session_help
    exit 0
fi

# Refuse to start a second launch tree when upgrading from the old
# nohup/setsid implementation. The new stop script can terminate it safely.
if [[ -s "$OLD_PID_FILE" ]]; then
    old_pid="$(cat "$OLD_PID_FILE")"
    if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
        notify "检测到旧版 ROS 2 后台进程，请先关闭"
        printf 'Legacy ROS 2 launch is still running (PID %s). Run stop_ros2.sh first.\n' "$old_pid" >&2
        exit 1
    fi
    rm -f "$OLD_PID_FILE"
fi

CONDA_SH="$CONDA_HOME/etc/profile.d/conda.sh"
ROS_SETUP="/opt/ros/$ROS_DISTRO_NAME/setup.bash"
WORKSPACE_SETUP="$PROJECT_DIR/ros2_ws/install/setup.bash"

for required in \
    "$CONDA_SH" \
    "$ROS_SETUP" \
    "$WORKSPACE_SETUP" \
    "$CONFIG_FILE" \
    "$FACE_FOLLOW_BEHAVIOR_CONFIG" \
    "$FACE_PERCEPTION_CONFIG"; do
    if [[ ! -r "$required" ]]; then
        notify "启动失败：缺少 $required"
        printf 'Missing required file: %s\n' "$required" >&2
        exit 1
    fi
done

if [[ ! "$TMUX_HISTORY_LIMIT" =~ ^[0-9]+$ ]] || (( TMUX_HISTORY_LIMIT < 2000 )); then
    printf 'Invalid ACIR_ROBOT_XSS_ROS2_TMUX_HISTORY_LIMIT: %s\n' "$TMUX_HISTORY_LIMIT" >&2
    exit 1
fi

if [[ ! "$FACE_FOLLOW_CONNECT_TIMEOUT" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
    printf 'Invalid ACIR_ROBOT_XSS_FACE_FOLLOW_CONNECT_TIMEOUT: %s\n' "$FACE_FOLLOW_CONNECT_TIMEOUT" >&2
    exit 1
fi

# Read the enabled-node list from the same YAML consumed by robot.launch.py.
# This avoids creating dead windows for capabilities disabled by the profile.
source "$CONDA_SH"
conda activate acir_robot_xss
mapfile -t ENABLED_NODES < <(
    python -c 'import sys, yaml
path, *known = sys.argv[1:]
data = (yaml.safe_load(open(path, encoding="utf-8")) or {}).get("ros2", {})
if data.get("enabled", True):
    configured = data.get("nodes", {})
    for name in known:
        if configured.get(name, True):
            print(name)' "$CONFIG_FILE" "${KNOWN_NODES[@]}"
)

if (( ${#ENABLED_NODES[@]} == 0 )); then
    notify "启动失败：配置中没有启用的 ROS 2 节点"
    printf 'No ROS 2 nodes are enabled in: %s\n' "$CONFIG_FILE" >&2
    exit 1
fi

FACE_FOLLOW_ENABLED="$({ python -c 'import sys, yaml
data = yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}
print("1" if data.get("enabled", True) else "0")' "$FACE_FOLLOW_BEHAVIOR_CONFIG"; } 2>/dev/null)"
face_follow_has_vision=0
face_follow_has_motion=0
for node in "${ENABLED_NODES[@]}"; do
    [[ "$node" == "vision" ]] && face_follow_has_vision=1
    [[ "$node" == "motion" ]] && face_follow_has_motion=1
done

START_FACE_FOLLOW=0
if [[ "$FACE_FOLLOW_ENABLED" == "1" ]] && \
   (( face_follow_has_vision == 1 && face_follow_has_motion == 1 )); then
    START_FACE_FOLLOW=1
fi

printf '\n===== %s ROS 2 per-node tmux session start =====\n' "$(date --iso-8601=seconds)" >>"$LOG_FILE"

# Desktop shortcuts already carry these variables. SSH shells usually do not,
# so recover them from the user's graphical systemd environment for display_node.
load_graphical_environment

# Use a temporary first window so history-limit is configured before the node
# panes are created. tmux only applies history-limit to newly created panes.
tmux new-session -d -s "$TMUX_SESSION" -n bootstrap "bash -lc 'exec sleep infinity'"
tmux set-option -t "$TMUX_SESSION" mouse on >/dev/null
tmux set-option -t "$TMUX_SESSION" history-limit "$TMUX_HISTORY_LIMIT" >/dev/null
tmux set-option -t "$TMUX_SESSION" renumber-windows on >/dev/null
for key in DISPLAY XAUTHORITY WAYLAND_DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS; do
    value="${!key:-}"
    if [[ -n "$value" ]]; then
        tmux set-environment -t "$TMUX_SESSION" "$key" "$value"
    fi
done

for node in "${ENABLED_NODES[@]}"; do
    target="$TMUX_SESSION:$node.0"
    node_log="$NODE_LOG_DIR/$node.log"
    printf '\n===== %s %s start =====\n' "$(date --iso-8601=seconds)" "$node" >>"$node_log"

    tmux new-window -d -t "$TMUX_SESSION" -n "$node" "bash -lc 'exec sleep infinity'"
    tmux set-window-option -t "$TMUX_SESSION:$node" remain-on-exit on >/dev/null

    printf -v pipe_command 'tee -a %q >> %q' "$node_log" "$LOG_FILE"
    tmux pipe-pane -o -t "$target" "$pipe_command"

    node_command="set -eo pipefail; source $(shell_quote "$CONDA_SH"); conda activate acir_robot_xss; source $(shell_quote "$ROS_SETUP"); source $(shell_quote "$WORKSPACE_SETUP"); cd $(shell_quote "$PROJECT_DIR"); exec ros2 launch acir_robot_xss_ros2 robot.launch.py config_file:=$(shell_quote "$CONFIG_FILE") node_name:=$node"
    printf -v node_shell 'bash -lc %q' "$node_command"
    tmux respawn-pane -k -t "$target" "$node_shell"
done

STARTED_WINDOWS=("${ENABLED_NODES[@]}")
if (( START_FACE_FOLLOW == 1 )); then
    target="$TMUX_SESSION:$FACE_FOLLOW_WINDOW.0"
    node_log="$NODE_LOG_DIR/$FACE_FOLLOW_WINDOW.log"
    printf '\n===== %s %s start =====\n' "$(date --iso-8601=seconds)" "$FACE_FOLLOW_WINDOW" >>"$node_log"

    tmux new-window -d -t "$TMUX_SESSION" -n "$FACE_FOLLOW_WINDOW" "bash -lc 'exec sleep infinity'"
    tmux set-window-option -t "$TMUX_SESSION:$FACE_FOLLOW_WINDOW" remain-on-exit on >/dev/null

    printf -v pipe_command 'tee -a %q >> %q' "$node_log" "$LOG_FILE"
    tmux pipe-pane -o -t "$target" "$pipe_command"

    face_follow_command="set -eo pipefail; source $(shell_quote "$CONDA_SH"); conda activate acir_robot_xss; source $(shell_quote "$ROS_SETUP"); source $(shell_quote "$WORKSPACE_SETUP"); cd $(shell_quote "$PROJECT_DIR"); exec python src/intelligence/behavior/face_follow/face_follow.py --behavior-config $(shell_quote "$FACE_FOLLOW_BEHAVIOR_CONFIG") --ros-config $(shell_quote "$CONFIG_FILE") --connect-timeout $(shell_quote "$FACE_FOLLOW_CONNECT_TIMEOUT")"
    printf -v face_follow_shell 'bash -lc %q' "$face_follow_command"
    tmux respawn-pane -k -t "$target" "$face_follow_shell"
    STARTED_WINDOWS+=("$FACE_FOLLOW_WINDOW")
else
    printf 'Face follow is not started: enabled=%s, vision=%s, motion=%s\n' \
        "$FACE_FOLLOW_ENABLED" "$face_follow_has_vision" "$face_follow_has_motion"
fi

manage_command="source $(shell_quote "$CONDA_SH"); conda activate acir_robot_xss; source $(shell_quote "$ROS_SETUP"); source $(shell_quote "$WORKSPACE_SETUP"); export ACIR_ROBOT_XSS_ROS2_CONFIG=$(shell_quote "$CONFIG_FILE"); cd $(shell_quote "$PROJECT_DIR"); exec bash -i"
printf -v manage_shell 'bash -lc %q' "$manage_command"
tmux new-window -d -t "$TMUX_SESSION" -n "$MANAGE_WINDOW" "$manage_shell"

tmux kill-window -t "$TMUX_SESSION:bootstrap"
tmux select-window -t "$TMUX_SESSION:${ENABLED_NODES[0]}"

sleep 2
failed_nodes=()
for node in "${STARTED_WINDOWS[@]}"; do
    pane_dead="$(tmux display-message -p -t "$TMUX_SESSION:$node.0" '#{pane_dead}' 2>/dev/null || printf '1')"
    if [[ "$pane_dead" == "1" ]]; then
        failed_nodes+=("$node")
    fi
done

if (( ${#failed_nodes[@]} > 0 )); then
    notify "部分 ROS 2 节点启动失败：${failed_nodes[*]}"
    printf 'Some ROS 2 nodes exited during startup: %s\n' "${failed_nodes[*]}" >&2
    print_session_help
    exit 1
fi

notify "ROS 2 节点已在独立 tmux 窗口中启动"
printf 'ROS 2 nodes started in tmux session: %s\n' "$TMUX_SESSION"
printf 'Started windows: %s\n' "${STARTED_WINDOWS[*]}"
printf 'History limit: %s lines per pane\n' "$TMUX_HISTORY_LIMIT"
print_session_help
