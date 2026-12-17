"""No Conda executable, hardware or network is used by these tests."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from runtime.conda_env import resolve


class RuntimeConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "test home"
        self.home.mkdir()
        self.config = self.home / "runtime.yaml"
        self.conf = yaml.safe_load((ROOT / "configs/runtime.yaml").read_text(encoding="utf-8"))
        self.write()
        env = patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home),
                                      "PATH": ""}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def write(self, **values):
        self.config.write_text(yaml.safe_dump({**self.conf, **values}), encoding="utf-8")

    def create(self, base, name="acir_robot_xss"):
        root = self.home / base
        paths = ["bin/conda", "etc/profile.d/conda.sh"]
        if name:
            paths.append(f"envs/{name}/bin/python")
        for rel in paths:
            f = root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.touch()
            f.chmod(0o755)
        return root

    def test_fallback_and_conda_exe(self):
        self.create("miniconda3", None)
        forge = self.create("miniforge3")
        self.assertEqual(resolve(self.config)[0], forge)
        ana = self.create("anaconda3")
        self.assertEqual(resolve(self.config)[0], ana)
        mini = self.create("miniconda3")
        self.assertEqual(resolve(self.config)[0], mini)
        os.environ["CONDA_EXE"] = str(ana / "bin/conda")
        self.assertEqual(resolve(self.config)[0], ana)
        self.write(conda_home="~/miniforge3")
        self.assertEqual(resolve(self.config)[0], forge)
        os.environ["ACIR_ROBOT_XSS_CONDA_HOME"] = str(mini)
        self.assertEqual(resolve(self.config)[0], mini)

    def test_pinned_invalid_home_fails(self):
        self.create("anaconda3")
        self.write(conda_home="~/missing")
        with self.assertRaisesRegex(ValueError, "missing"):
            resolve(self.config)

    def test_custom_environment(self):
        root = self.create("custom", "xss2")
        self.write(conda_home=str(root), env_name="xss2")
        python = root / "envs/xss2/bin/python"
        self.assertEqual(resolve(self.config)[2], python)
        self.write(env_prefix=str(python.parent.parent))
        self.assertEqual(resolve(self.config)[2], python)
        self.write()
        os.environ["ACIR_ROBOT_XSS_PYTHON"] = str(python)
        self.assertEqual(resolve(self.config)[2], python)

    def test_install_may_create_environment(self):
        root = self.create("anaconda3", None)
        with self.assertRaises(ValueError):
            resolve(self.config)
        self.assertEqual(resolve(self.config, install=True)[1], root / "envs/acir_robot_xss")
        os.environ["XSS_ENV_NAME"] = "demo"
        self.assertEqual(resolve(self.config, install=True)[1], root / "envs/demo")

    def test_entrypoints_use_shared_resolver(self):
        for rel in ("tools/ros2/start_ros2.sh", "examples/dialogue_robot/run_ros2_dialogue.sh",
                    "tools/xiaosuansuan", "run_python.sh", "install/install.sh"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("xss_resolve_runtime", text)
            self.assertNotIn("conda activate acir_robot_xss", text)
            self.assertNotRegex(text, r"/(anaconda3|miniconda3|miniforge3)")
        launch = ROOT / "ros2_ws/src/acir_robot_xss_ros2/launch/robot.launch.py"
        self.assertIn("conda_env.py", launch.read_text(encoding="utf-8"))
