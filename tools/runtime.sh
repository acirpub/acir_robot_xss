#!/usr/bin/env bash
# Source this file before Conda is active. Paths are data, never eval'ed.
xss_resolve_runtime() {
    local root="$1" resolved
    local -a fields
    shift
    resolved="$(/usr/bin/python3 -I "$root/src/runtime/conda_env.py" "$@")" || return 1
    mapfile -t fields <<<"$resolved"
    [[ ${#fields[@]} == 5 ]] || return 1
    CONDA_HOME="${fields[0]}"
    CONDA_SH="$CONDA_HOME/etc/profile.d/conda.sh"
    ENV_DIR="${fields[1]}"
    CONDA_PYTHON="${fields[2]}"
    ENV_NAME="${fields[3]}"
    ROS_DISTRO_NAME="${fields[4]}"
}
