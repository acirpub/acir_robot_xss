import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from acir_robot_xss.cli import main
    from acir_robot_xss.cli.client_factory import CliConfig, create_client
    from acir_robot_xss.cli.context import CliContext
    from acir_robot_xss.cli.direct_client import DirectClient
    from acir_robot_xss.cli.errors import CliError
    from acir_robot_xss.cli.parser import build_parser
except ModuleNotFoundError:
    from src.cli import main
    from src.cli.client_factory import CliConfig, create_client
    from src.cli.context import CliContext
    from src.cli.direct_client import DirectClient
    from src.cli.errors import CliError
    from src.cli.parser import build_parser


class CliTests(unittest.TestCase):
    def test_parser_say(self):
        args = build_parser().parse_args(["say", "你好", "--voice", "zf_002"])
        self.assertEqual(args.command, "say")
        self.assertEqual(args.text, "你好")
        self.assertEqual(args.voice, "zf_002")

    def test_status_uses_audio_and_speech_module_names(self):
        self.assertEqual(build_parser().parse_args(["status", "audio"]).module, "audio")
        self.assertEqual(build_parser().parse_args(["status", "speech"]).module, "speech")
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["status", "voice"])

    def test_parser_motion_head(self):
        args = build_parser().parse_args(["move", "head", "left", "30"])
        self.assertEqual(args.move_action, "head")
        self.assertEqual(args.direction, "left")
        self.assertEqual(args.angle, 30)

    def test_parser_preserves_legacy_arm_syntax(self):
        args = build_parser().parse_args(["move", "arm", "left", "up", "5"])
        self.assertEqual(args.parts, ["left", "up", "5"])

    def test_expression_alias(self):
        args = build_parser().parse_args(["expression", "happy"])
        self.assertEqual(args.display_action, "expression")

    def test_display_text_is_persistent_and_clear_is_explicit(self):
        args = build_parser().parse_args(["display", "text", "bottom", "hello"])
        self.assertFalse(hasattr(args, "duration"))
        args = build_parser().parse_args(["display", "clear"])
        self.assertEqual(args.display_action, "clear")
        self.assertEqual(args.region, "all")

    def test_version_is_hardware_free(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--json", "version"]), 0)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["data"]["cli_version"])

    def test_context_does_not_create_backend_until_used(self):
        context = CliContext(args=object())
        self.assertIsNone(context._client)
        context.close()

    def test_cli_config_selects_direct_backend(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "cli.yaml"
            path.write_text("cli:\n  backend: direct\n", encoding="utf-8")
            config = CliConfig.load(path)
            self.assertEqual(config.backend, "direct")
            client = create_client(config)
            self.assertIsInstance(client, DirectClient)
            client.close()

    def test_cli_config_selects_ros2_without_command_line_option(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "cli.yaml"
            path.write_text("cli:\n  backend: ros2\n", encoding="utf-8")
            config = CliConfig.load(path)
            self.assertEqual(config.backend, "ros2")
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["--backend", "direct", "version"])

    def test_invalid_backend_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "cli.yaml"
            path.write_text("cli:\n  backend: automatic\n", encoding="utf-8")
            with self.assertRaises(CliError):
                CliConfig.load(path)


if __name__ == "__main__":
    unittest.main()
