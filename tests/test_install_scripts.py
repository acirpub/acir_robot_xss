from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
ONLINE_INSTALLER = ROOT / "install" / "install.sh"
BUNDLE_INSTALLER = ROOT / "install" / "bundle" / "install.sh"


class InstallScriptTests(unittest.TestCase):
    def test_bundle_installs_named_conda_environment(self):
        text = BUNDLE_INSTALLER.read_text(encoding="utf-8")
        self.assertIn('ENV_NAME="${XSS_ENV_NAME:-acir_robot_xss}"', text)
        self.assertIn('ENV_DIR="$(realpath -m -- "$CONDA_BASE/envs/$ENV_NAME")"', text)
        self.assertIn('printf \'%s\\n\' "$ENV_DIR" >"$TARGET/conda_prefix"', text)
        self.assertIn('conda activate %s', text)
        self.assertNotIn('mkdir "$TARGET/conda"', text)

    def test_online_installer_creates_same_default_environment_name(self):
        text = ONLINE_INSTALLER.read_text(encoding="utf-8")
        self.assertIn('ENV_NAME="${XSS_ENV_NAME:-acir_robot_xss}"', text)
        self.assertIn('$CONDA_BASE/envs/$ENV_NAME', text)
        self.assertIn('conda activate %s', text)

    def test_shell_syntax(self):
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash is not installed on this development host")
        for script in (ONLINE_INSTALLER, BUNDLE_INSTALLER):
            subprocess.run([bash, "-n", str(script)], check=True)


if __name__ == "__main__":
    unittest.main()
