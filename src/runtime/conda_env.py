"""Resolve the Linux runtime before activating Conda. No robot imports."""
import argparse
import os
from pathlib import Path
import re
import shutil
import sys

try:
    import yaml
except ImportError:
    sys.exit("Missing system PyYAML. Install python3-yaml on Ubuntu.")


def _path(value):
    path = Path(value).expanduser()
    if not path.is_absolute() or any(c in str(path) for c in "\r\n"):
        raise ValueError(f"Expected an absolute path or ~/...: {value!r}")
    return path


def _executable(path):
    return path.is_file() and os.access(path, os.X_OK)


def resolve(config, *, install=False):
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    keys = {"conda_home", "env_name", "env_prefix", "ros_distro"}
    if not isinstance(settings, dict) or settings.keys() - keys:
        raise ValueError(f"Expected conda_home, env_name, ros_distro and optional env_prefix in {config}")
    if any(not isinstance(v, str) or not v.strip() for v in settings.values()):
        raise ValueError(f"Use a nonempty string or auto in {config}")
    env = os.environ
    name = ((env.get("XSS_ENV_NAME") if install else None)
            or env.get("ACIR_ROBOT_XSS_ENV_NAME") or settings["env_name"])
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError(f"Invalid environment name: {name!r}")

    # Keep the existing installer and CLI overrides, but never silently replace
    # a deliberately pinned installation with another distribution.
    base = env.get("ACIR_ROBOT_XSS_CONDA_HOME") or settings["conda_home"]
    if install and env.get("XSS_CONDA_EXE"):
        base = str(_path(env["XSS_CONDA_EXE"]).resolve().parents[1])
    custom = ((env.get("XSS_ENV_DIR") if install else None)
              or env.get("ACIR_ROBOT_XSS_ENV_PREFIX") or settings.get("env_prefix", "auto"))
    override = None if install else env.get("ACIR_ROBOT_XSS_PYTHON")
    if override:
        python = _path(override)
        if not _executable(python) or python.parent.name != "bin":
            raise ValueError(f"Invalid ACIR_ROBOT_XSS_PYTHON: {python}")
        custom = str(python.parent.parent)
    prefix = None if custom == "auto" else _path(custom)
    distro = env.get("ACIR_ROBOT_XSS_ROS_DISTRO") or settings["ros_distro"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", distro):
        raise ValueError(f"Invalid ROS distribution: {distro!r}")
    candidates = []
    if override and prefix.parent.name == "envs" and not env.get("ACIR_ROBOT_XSS_CONDA_HOME"):
        base = str(prefix.parent.parent)
    if base != "auto":
        candidates.append(_path(base))
    elif prefix and prefix.parent.name == "envs":
        candidates.append(prefix.parent.parent)
    else:
        exe = env.get("CONDA_EXE")
        if exe and Path(exe).is_absolute() and _executable(Path(exe)):
            candidates.append(Path(exe).resolve().parents[1])
        candidates.extend(Path.home() / d for d in ("miniconda3", "anaconda3", "miniforge3"))
        found = shutil.which("conda")
        if found:
            candidates.append(Path(found).resolve().parents[1])

    valid = []
    for home in dict.fromkeys(candidates):
        if not (_executable(home / "bin/conda") and (home / "etc/profile.d/conda.sh").is_file()):
            continue
        target = prefix or home / "envs" / name
        executable = python if override else target / "bin/python"
        result = (home, target, executable, name, distro)
        if _executable(executable):
            return result
        valid.append(result)
    if install and valid:
        return valid[0]
    checked = ", ".join(map(str, candidates))
    raise ValueError(f"Cannot locate Conda and environment {prefix or name}. "
                     f"Checked: {checked}. Check {config} and ACIR_ROBOT_XSS_* overrides.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="allow a new environment")
    parser.add_argument("--python", action="store_true", help="print only the interpreter")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    config = Path(os.getenv("ACIR_ROBOT_XSS_CONFIG_DIR") or root / "configs").expanduser() / "runtime.yaml"
    try:
        values = resolve(config, install=args.install)
    except (OSError, KeyError, ValueError, yaml.YAMLError) as exc:
        parser.error(f"{config}: {exc}")
    if args.python:
        print(values[2])
    else:
        print(*values, sep="\n")


if __name__ == "__main__":
    main()
