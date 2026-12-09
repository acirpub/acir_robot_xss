"""Direct-capability ASR -> LLM -> expression/motion -> TTS example.

This example opens robot hardware directly. Run it only after the legacy robot
process and ROS 2 capability nodes have been stopped.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import importlib.util
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import ssl
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml

ROOT = Path(__file__).resolve().parents[2]
try:
    from acir_robot_xss.capabilities import (  # type: ignore
        Audio, AudioConfig, Gestures, Input, InputConfig, JointTarget, Motion,
        MotionConfig, Display, DisplayConfig,
    )
    from acir_robot_xss.capabilities.types import Code  # type: ignore
    from acir_robot_xss.intelligence import Speech, SpeechConfig  # type: ignore
except ModuleNotFoundError as exc:
    if not exc.name or not exc.name.startswith("acir_robot_xss"):
        raise
    # The source tree maps src/ to the installed name acir_robot_xss. Recreate
    # that package mapping for a checkout that has not been installed editable.
    package_spec = importlib.util.spec_from_file_location(
        "acir_robot_xss",
        ROOT / "src" / "__init__.py",
        submodule_search_locations=[str(ROOT / "src")],
    )
    if package_spec is None or package_spec.loader is None:
        raise RuntimeError("Unable to bootstrap acir_robot_xss from the source tree")
    package = importlib.util.module_from_spec(package_spec)
    sys.modules[package_spec.name] = package
    package_spec.loader.exec_module(package)
    from acir_robot_xss.capabilities import (  # type: ignore
        Audio, AudioConfig, Gestures, Input, InputConfig, JointTarget, Motion,
        MotionConfig, Display, DisplayConfig,
    )
    from acir_robot_xss.capabilities.types import Code  # type: ignore
    from acir_robot_xss.intelligence import Speech, SpeechConfig  # type: ignore

log = logging.getLogger("direct_dialogue_robot")


def _load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in {path}")
    return data


def _resolved(base: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def _endpoint(base_url: str) -> str:
    value = base_url.strip().rstrip("/")
    if not value.startswith("https://") and not value.startswith("http://"):
        raise ValueError("llm.base_url must be an http(s) URL")
    return value if value.endswith("/chat/completions") else value + "/chat/completions"


def trusted_ssl_context(extra_ca_file: str = "") -> ssl.SSLContext:
    """Keep verification enabled and merge packaged plus host trust stores."""
    context = ssl.create_default_context()
    system_bundle = Path("/etc/ssl/certs/ca-certificates.crt")
    if system_bundle.is_file():
        context.load_verify_locations(cafile=str(system_bundle))
    if extra_ca_file:
        path = Path(extra_ca_file).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Configured CA file does not exist: {path}")
        context.load_verify_locations(cafile=str(path))
    return context


@dataclass(frozen=True)
class Decision:
    reply: str
    expression: str
    action: str
    angle_deg: float | None = None
    explicit_action: bool = False


_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3,
              "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100}


def _chinese_integer(text: str) -> int | None:
    if not text or any(char not in _CN_DIGITS and char not in _CN_UNITS for char in text):
        return None
    total = current = 0
    for char in text:
        if char in _CN_DIGITS:
            current = _CN_DIGITS[char]
        else:
            total += (current or 1) * _CN_UNITS[char]
            current = 0
    return total + current


def explicit_angle_degrees(text: str) -> float | None:
    compact = "".join(text.translate(str.maketrans("０１２３４５６７８９．", "0123456789.")).split())
    match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)(?:度|°)", compact)
    if not match:
        match = re.search(r"(?:到|至)(\d+(?:\.\d+)?)(?!\d)", compact)
    if match:
        value = float(match.group(1))
        return value if .5 <= value <= 180 else None
    match = re.search(r"([零〇一二两三四五六七八九十百]+)(?:度|°)", compact)
    value = _chinese_integer(match.group(1)) if match else None
    return float(value) if value is not None and .5 <= value <= 180 else None


def parse_decision(raw: str, expressions: set[str], actions: set[str], max_chars: int) -> Decision:
    """Parse and validate the model response; never pass model parameters to hardware."""
    if not isinstance(raw, str):
        raise ValueError("Model content is not text")
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start < 0:
            raise ValueError("Model did not return a JSON object")
        value, _ = json.JSONDecoder().raw_decode(text[start:])
    if not isinstance(value, dict):
        raise ValueError("Model response must be a JSON object")
    if set(value) != {"reply", "expression", "action"}:
        raise ValueError("Model JSON must contain exactly reply/expression/action")
    reply = value["reply"]
    expression = value["expression"]
    action = value["action"]
    if not isinstance(reply, str) or not reply.strip() or len(reply.strip()) > max_chars:
        raise ValueError(f"reply must be nonempty and at most {max_chars} characters")
    if expression not in expressions:
        log.warning("Unsupported model expression %r; using neutral", expression)
        expression = "neutral" if "neutral" in expressions else sorted(expressions)[0]
    if action not in actions:
        # Never execute an invented command, but keep the valid spoken reply.
        log.warning("Unsupported model action %r; suppressing motion", action)
        action = "none"
    return Decision(reply.strip(), expression, action)


def apply_explicit_action_rules(user: str, decision: Decision, actions: set[str]) -> Decision:
    """Resolve unambiguous spoken commands without asking the LLM to guess a gesture."""
    compact = "".join(user.split())
    right = ("头往右转", "头向右转", "往右转头", "向右转头", "把头转向右", "头转右")
    left = ("头往左转", "头向左转", "往左转头", "向左转头", "把头转向左", "头转左")
    up = ("抬头", "头往上抬", "头向上抬", "把头抬起来", "向上抬头")
    down = ("低头", "头往下低", "头向下低", "把头低下来", "向下低头")
    left_arm = any(side in compact for side in ("左手", "左臂")) and any(
        verb in compact for verb in ("抬", "举", "升"))
    right_arm = any(side in compact for side in ("右手", "右臂")) and any(
        verb in compact for verb in ("抬", "举", "升"))
    left_point = any(phrase in compact for phrase in ("左手指向", "左臂指向", "指向左边", "指向左侧"))
    right_point = any(phrase in compact for phrase in ("右手指向", "右臂指向", "指向右边", "指向右侧"))
    negated = any(word in compact for word in ("不要", "不用", "别", "停止"))
    action = decision.action
    reply = decision.reply
    angle = explicit_angle_degrees(compact)
    explicit = False
    if left_point:
        action = "none" if negated else ("point_left" if "point_left" in actions else "none")
        if action == "point_left":
            reply = "好的，我试试。"
            explicit = True
    elif right_point:
        action = "none" if negated else ("point_right" if "point_right" in actions else "none")
        if action == "point_right":
            reply = "好的，我试试。"
            explicit = True
    elif left_arm:
        action = "none" if negated else ("move_left_arm" if "move_left_arm" in actions else "none")
        if action == "move_left_arm":
            reply = "好的，我试试。"
            explicit = True
    elif right_arm:
        action = "none" if negated else ("move_right_arm" if "move_right_arm" in actions else "none")
        if action == "move_right_arm":
            reply = "好的，我试试。"
            explicit = True
    elif any(marker in compact for marker in right):
        action = "none" if negated else ("turn_head_right" if "turn_head_right" in actions else "none")
        if action == "turn_head_right":
            reply = "好的，我试试。"
            explicit = True
    elif any(marker in compact for marker in left):
        action = "none" if negated else ("turn_head_left" if "turn_head_left" in actions else "none")
        if action == "turn_head_left":
            reply = "好的，我试试。"
            explicit = True
    elif any(marker in compact for marker in up):
        action = "none" if negated else ("head_up" if "head_up" in actions else "none")
        if action == "head_up":
            reply = "好的，我试试。"
            explicit = True
    elif any(marker in compact for marker in down):
        action = "none" if negated else ("head_down" if "head_down" in actions else "none")
        if action == "head_down":
            reply = "好的，我试试。"
            explicit = True
    elif any(marker in compact for marker in ("点头", "点点头")):
        action = "none" if negated else ("nod" if "nod" in actions else "none")
        if action == "nod":
            reply = "好的，我试试。"
            explicit = True
    elif "表情" in compact and not any(marker in compact for marker in (
            "点头", "摇头", "挥手", "抬手", "手臂", "转头", "头往", "头向", "复位", "回零")):
        action = "none"
    elif action == "nod" and not any(marker in compact for marker in (
            "点头", "同意", "赞同", "确认", "没错", "对的", "是的", "好的", "可以",
            "谢谢", "感谢")):
        action = "none"
    parameterized = {"move_left_arm", "move_right_arm", "point_left", "point_right",
                     "turn_head_left", "turn_head_right", "head_up", "head_down"}
    return Decision(reply, decision.expression, action,
                    angle if action in parameterized else None, explicit)


class CompatibleChatClient:
    def __init__(self, config: dict):
        env_name = str(config.get("api_key_env", "LLM_API_KEY"))
        self.api_key = os.environ.get(env_name, "").strip()
        if not self.api_key:
            raise RuntimeError(f"Missing online model key: set environment variable {env_name}")
        self.url = _endpoint(str(os.environ.get("LLM_BASE_URL") or config["base_url"]))
        self.model = str(os.environ.get("LLM_MODEL") or config["model"]).strip()
        self.timeout = float(config.get("timeout_seconds", 30))
        self.network_retries = int(config.get("network_retries", 2))
        self.retry_backoff = float(config.get("retry_backoff_seconds", .5))
        self.temperature = float(config.get("temperature", .4))
        self.json_mode = bool(config.get("json_mode", True))
        self.ssl_context = trusted_ssl_context(str(config.get("ca_file") or ""))
        if (not self.model or not 1 <= self.timeout <= 120 or not 0 <= self.temperature <= 2
                or not 0 <= self.network_retries <= 5 or not 0 <= self.retry_backoff <= 10):
            raise ValueError("Invalid LLM model/timeout/temperature")

    def _request(self, messages: list[dict], json_mode: bool) -> str:
        body = {"model": self.model, "messages": messages, "temperature": self.temperature}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        request = Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"},
            method="POST",
        )
        for attempt in range(self.network_retries + 1):
            try:
                with urlopen(request, timeout=self.timeout, context=self.ssl_context) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                break
            except HTTPError as exc:
                detail = exc.read(2048).decode("utf-8", errors="replace")
                raise RuntimeError(f"LLM HTTP {exc.code}: {detail}") from exc
            except (URLError, TimeoutError) as exc:
                if attempt >= self.network_retries:
                    raise RuntimeError(f"LLM network error after {attempt + 1} attempts: {exc}") from exc
                delay = self.retry_backoff * (2 ** attempt)
                log.warning("Temporary LLM network failure; retry %d/%d in %.1fs: %s",
                            attempt + 1, self.network_retries, delay, exc)
                time.sleep(delay)
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("LLM response lacks choices[0].message.content") from exc
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("LLM returned empty content")
        return content

    def complete(self, messages: list[dict]) -> str:
        try:
            return self._request(messages, self.json_mode)
        except RuntimeError as exc:
            # Some compatible providers do not implement response_format.
            if not self.json_mode or "HTTP 400" not in str(exc):
                raise
            log.warning("Provider rejected JSON mode; retrying with prompt-only JSON constraint")
            return self._request(messages, False)


class _LegacySafeActions:
    """Fixed gesture vocabulary. The LLM never supplies angles, IDs or speeds."""
    JOINT_ACTIONS = {
        "nod": ("head_pitch", 6, 30, "single"),
        "shake_head": ("head_yaw", 10, 40, "double"),
        "move_left_arm": ("left_arm_swing", 20, 60, "single"),
        "move_right_arm": ("right_arm_swing", 20, 60, "single"),
        "point_left": ("left_arm_point", 25, 60, "single"),
        "point_right": ("right_arm_point", 25, 60, "single"),
    }

    def __init__(self, motion: Motion | None):
        self.motion = motion
        self._joints = {j.name: j for j in motion.config.joints} if motion else {}

    @property
    def available(self) -> set[str]:
        return {"none"} | {name for name, (joint, *_rest) in self.JOINT_ACTIONS.items() if joint in self._joints}

    def _current(self, name: str) -> float:
        status = next(item for item in self.motion.get_status() if item.name == name)
        if not status.position_valid or status.state in {"ERROR", "OFFLINE", "MOVING"}:
            raise RuntimeError(f"Joint is not ready for gesture: {name} ({status.state})")
        joint = self._joints[name]
        if not joint.min_position <= status.position <= joint.max_position:
            raise RuntimeError(f"Joint starts outside configured limits: {name}")
        return status.position

    def _target(self, name: str, baseline: float, delta: float, sign: int) -> float | None:
        joint = self._joints[name]
        value = baseline + sign * delta
        return value if joint.min_position <= value <= joint.max_position else None

    def _move_gesture(self, name: str, position: float, speed: float) -> None:
        """Bounded demonstration move without precision-arrival acceptance."""
        before = self._current(name)
        result = self.motion.set_positions([JointTarget(name, position, speed)])
        if result.code != Code.OK:
            raise RuntimeError(f"Gesture command failed: {result.message}")
        deadline = time.monotonic() + min(3., abs(position - before) / speed + .6)
        stopped = False
        try:
            while time.monotonic() < deadline:
                status = next(item for item in self.motion.get_status() if item.name == name)
                if not status.position_valid or status.state in {"ERROR", "OFFLINE"}:
                    raise RuntimeError(f"Gesture feedback failed: {name} ({status.state})")
                if status.state == "IDLE":
                    stopped = True  # Motion reached tolerance and applied stop itself.
                    break
                time.sleep(.05)
        finally:
            if not stopped:
                stop_result = self.motion.stop([name])
                if stop_result.code != Code.OK:
                    raise RuntimeError(f"Gesture stop failed: {stop_result.message}")

    def zero_all(self, head_speed_deg: float = 30, arm_speed_deg: float = 60) -> None:
        """Move every configured joint sequentially to logical zero; never writes servo origins."""
        if self.motion is None:
            return
        for configured in self.motion.config.joints:
            name = configured.name
            if not configured.min_position <= 0 <= configured.max_position:
                raise RuntimeError(f"Logical zero is outside configured limits: {name}")
            deadline = time.monotonic() + 3
            while True:
                status = next(item for item in self.motion.get_status() if item.name == name)
                if status.position_valid and status.state not in {"ERROR", "OFFLINE", "MOVING"}:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"No valid startup feedback for zeroing: {name} ({status.state})")
                time.sleep(.05)
            if abs(status.position) <= configured.tolerance:
                log.info("[STARTUP_ZERO] joint=%s already_zero actual_deg=%.2f", name,
                         math.degrees(status.position))
                continue
            requested = arm_speed_deg if name.startswith(("left_arm_", "right_arm_")) else head_speed_deg
            speed = min(math.radians(requested), configured.max_velocity)
            if speed < math.radians(1):
                raise RuntimeError(f"Configured zeroing speed is below hardware minimum: {name}")
            log.info("[STARTUP_ZERO] joint=%s actual_deg=%.2f target_deg=0 speed_deg_s=%.1f",
                     name, math.degrees(status.position), math.degrees(speed))
            result = self.motion.set_positions([JointTarget(name, 0., speed)])
            if result.code != Code.OK:
                raise RuntimeError(f"Startup zero command failed for {name}: {result.message}")
            move_deadline = time.monotonic() + min(10., abs(status.position) / speed + 1.)
            stopped = False
            try:
                while time.monotonic() < move_deadline:
                    current = next(item for item in self.motion.get_status() if item.name == name)
                    if not current.position_valid or current.state in {"ERROR", "OFFLINE"}:
                        raise RuntimeError(f"Startup zero feedback failed: {name} ({current.state})")
                    if current.state == "IDLE":
                        stopped = True
                        break
                    time.sleep(.05)
            finally:
                if not stopped:
                    stop_result = self.motion.stop([name])
                    if stop_result.code != Code.OK:
                        raise RuntimeError(f"Startup zero stop failed for {name}: {stop_result.message}")
            final = next(item for item in self.motion.get_status() if item.name == name)
            log.info("[STARTUP_ZERO] joint=%s completed actual_deg=%.2f", name,
                     math.degrees(final.position) if final.position_valid else float("nan"))

    def run(self, action: str) -> None:
        if action == "none":
            return
        if action not in self.available:
            raise RuntimeError(f"Action is unavailable on this robot: {action}")
        name, delta_deg, speed_deg, pattern = self.JOINT_ACTIONS[action]
        joint = self._joints[name]
        baseline = self._current(name)
        delta = math.radians(delta_deg)
        speed = min(math.radians(speed_deg), joint.max_velocity)
        plus = self._target(name, baseline, delta, 1)
        minus = self._target(name, baseline, delta, -1)
        if plus is None and minus is None:
            raise RuntimeError(f"No room inside limits for gesture: {action}")
        sequence = []
        if pattern == "double" and plus is not None and minus is not None:
            sequence.extend((plus, minus))
        else:
            sequence.append(plus if plus is not None else minus)
        sequence.append(baseline)
        for position in sequence:
            self._move_gesture(name, position, speed)
            time.sleep(.12)


# Compatibility name for callers/tests written before gestures became a
# reusable Motion capability. New behavior is implemented in motion/gestures.py.
SafeActions = Gestures


def ensure_no_legacy_owners() -> None:
    """Legacy processes do not use the new cooperative device locks."""
    proc = Path("/proc")
    if not proc.is_dir():
        return
    for process in proc.iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            command = (process / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except (OSError, PermissionError):
            continue
        if any(marker in command for marker in ("talkrobot.main", "move_node.py", "expression_server.py")):
            raise RuntimeError(f"Stop the legacy robot application before this test (PID {process.name})")


class DialogueRobot:
    def __init__(self, config_path: Path, *, no_display=False, no_motion=False, no_input=False):
        self.config_path = config_path.resolve()
        data = _load_yaml(self.config_path)
        base = self.config_path.parent
        self.llm_config = data["llm"]
        cap = data["capabilities"]
        dialog = data["dialogue"]
        self.audio_config = AudioConfig.from_yaml(_resolved(base, cap["audio_config"]))
        self.speech_config = SpeechConfig.from_yaml(_resolved(base, cap["speech_config"]))
        self.display_config = DisplayConfig.from_yaml(_resolved(base, cap["display_config"]))
        self.motion_config = MotionConfig.from_yaml(_resolved(base, cap["motion_config"]))
        self.enable_input = bool(cap.get("enable_input", False)) and not no_input
        self.input_config = (InputConfig.from_yaml(_resolved(base, cap["input_config"]))
                             if self.enable_input else None)
        self.enable_display = bool(cap.get("enable_display", True)) and not no_display
        self.enable_motion = bool(cap.get("enable_motion", True)) and not no_motion
        self.zero_on_start = bool(cap.get("zero_on_start", True))
        self.zero_head_speed_deg = float(cap.get("zero_head_speed_deg", 85.94))
        self.zero_arm_speed_deg = float(cap.get("zero_arm_speed_deg", 171.89))
        self.name = str(dialog.get("robot_name", "小算算"))
        self.welcome = str(dialog.get("welcome_text", "您好，我是小算算。"))
        self.exit_phrases = tuple(str(x) for x in dialog.get("exit_phrases", []))
        self.reply_max_chars = int(dialog.get("reply_max_chars", 300))
        self.spoken_text_duration = float(dialog.get("spoken_text_duration", 5))
        self.listening_text = str(dialog.get("listening_text", "正在聆听"))
        self.speaking_text = str(dialog.get("speaking_text", "正在说话"))
        bindings = dialog.get("input_bindings", {}) or {}
        if not isinstance(bindings, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in bindings.items()):
            raise ValueError("dialogue.input_bindings must be a string mapping")
        self.input_bindings = dict(bindings)
        if self.spoken_text_duration < 0:
            raise ValueError("dialogue.spoken_text_duration must be nonnegative")
        self.log_path = _resolved(base, dialog.get("log_file", "../test_results/dialogue_robot.jsonl"))
        self.max_history_turns = int(self.llm_config.get("max_history_turns", 6))
        self.stack = ExitStack()
        self.audio = self.speech = self.display = self.motion = self.input = None
        self.actions = Gestures(None)
        self.asr_queue = queue.Queue(10)
        self.history: list[dict] = []
        self._ui_guard = threading.Lock()
        self._ui_epoch = 0
        self._ui_timer = None
        self._speech_guard = threading.Lock()
        self._speech_task = None

    def _system_prompt(self, expressions: set[str], actions: set[str]) -> str:
        return (
            f"你是机器人{self.name}，用自然、简洁的中文与用户交流。"
            "你必须只输出一个JSON对象，不要输出Markdown或额外文字。"
            "对象必须且只能包含reply、expression、action三个字段。"
            f"expression只能是：{sorted(expressions)}；action只能是：{sorted(actions)}。"
            "表情选择规则：neutral=平静中性，happy=高兴友好，angry=生气，"
            "dizzy=眩晕或被绕晕，disgust=明确厌恶，sad=难过，fear=害怕，"
            "surprise=惊讶，sympathy=同情、安慰或关心，sleep=明确进入睡眠或休息状态，"
            "silent=明确进入安静、闭嘴或不打扰状态。"
            "根据当前语义选择最匹配的一种；没有明显情绪时使用neutral，"
            "angry、disgust、fear不得因普通问答随意使用。"
            "动作应克制：普通信息问答通常用none；greet用于主动或正式打招呼，"
            "wave_left_hand、wave_right_hand用于挥手，nod用于赞同、确认或感谢，"
            "shake_head用于明确否认，turn_head_left、turn_head_right分别用于明确要求向左、向右转头，"
            "head_up、head_down分别用于明确要求抬头、低头，"
            "move_left_arm、move_right_arm用于明确要求抬起对应手臂，"
            "point_left、point_right用于明确要求指向对应方向，"
            "surprise用于明显惊讶，reset仅在明确要求复位时使用。"
            "用户仅要求做某种表情时只选择expression，action必须为none；不得用nod代替左右转头。"
            "只有用户明确要求点头，或语义明确表示同意、确认、感谢时才可使用nod；普通问答使用none。"
            "动作相关回复不要声称动作已经完成，可使用‘好的’或‘我试试’。"
            "不要在reply中描述自己正在执行的内部控制指令。"
        )

    def start(self) -> None:
        ensure_no_legacy_owners()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.enable_motion:
                self.motion = self.stack.enter_context(Motion(self.motion_config))
            self.actions = Gestures(self.motion)
            if self.zero_on_start and self.motion:
                self.actions.zero_all(self.zero_head_speed_deg, self.zero_arm_speed_deg)
            if self.enable_display:
                self.display = self.stack.enter_context(Display(self.display_config))
            self.audio = self.stack.enter_context(Audio(self.audio_config))
            self.speech = self.stack.enter_context(Speech(self.audio, self.speech_config))
            self.subscription = self.speech.subscribe_asr(self._on_asr)
            self.stack.callback(self.subscription.close)
            if self.enable_input:
                try:
                    self.input = self.stack.enter_context(Input(self.input_config))
                    self.input_subscription = self.input.subscribe_events(self._on_input)
                    self.stack.callback(self.input_subscription.close)
                except Exception:
                    self.input = None
                    self.input_subscription = None
                    log.exception(
                        "Input unavailable; keyboard interruption is disabled, continuing dialogue"
                    )
            self._show_listening()
        except BaseException:
            self.stack.close()
            raise

    def close(self) -> None:
        with self._speech_guard:
            task = self._speech_task
        if task is not None and not task.done:
            task.cancel()
        with self._ui_guard:
            self._ui_epoch += 1
            if self._ui_timer:
                self._ui_timer.cancel()
                self._ui_timer = None
        self.stack.close()

    def _on_input(self, event) -> None:
        """Apply this application's binding without adding policy to Input."""
        if event.event_type != "pressed":
            return
        if self.input_bindings.get(event.input_id) != "interrupt_and_listen":
            return
        with self._speech_guard:
            task = self._speech_task
            active = task is not None and not task.done
            if active:
                task.cancel()
        if not active:
            return
        log.info("TTS interrupted by input=%s key=%s", event.input_id, event.key_code)
        self._show_interrupted_listening()

    def _show_interrupted_listening(self) -> None:
        self._next_ui_epoch()
        if not self.display:
            return
        try:
            self.display.set_text("top", self.listening_text, duration=0, alignment="center")
            self.display.set_text("bottom", "", duration=0)
        except Exception:
            log.exception("Failed to show listening state after input interruption")

    def _next_ui_epoch(self) -> int:
        with self._ui_guard:
            self._ui_epoch += 1
            if self._ui_timer:
                self._ui_timer.cancel()
                self._ui_timer = None
            return self._ui_epoch

    def _show_listening(self, expected_epoch=None) -> None:
        if not self.display:
            return
        with self._ui_guard:
            if expected_epoch is not None and expected_epoch != self._ui_epoch:
                return
            self._ui_timer = None
        try:
            self.display.set_text("top", self.listening_text, duration=0, alignment="center")
        except Exception:
            log.exception("Failed to show listening state")

    def _schedule_listening(self, epoch: int) -> None:
        if not self.display:
            return
        if self.spoken_text_duration == 0:
            return
        timer = threading.Timer(self.spoken_text_duration, self._show_listening, args=(epoch,))
        timer.daemon = True
        with self._ui_guard:
            if epoch != self._ui_epoch:
                return
            self._ui_timer = timer
        timer.start()

    def _on_asr(self, result) -> None:
        try:
            self.asr_queue.put_nowait(result.text.strip())
        except queue.Full:
            log.warning("ASR queue full; dropping utterance")

    def _log_turn(self, user: str, decision: Decision | None, error: str = "") -> None:
        row = {
            "timestamp": time.time(), "user": user,
            "reply": decision.reply if decision else "",
            "expression": decision.expression if decision else "",
            "action": decision.action if decision else "",
            "angle_deg": decision.angle_deg if decision else None,
            "explicit_action": decision.explicit_action if decision else False,
            "error": error,
        }
        with self.log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _expressions(self) -> set[str]:
        return set(self.display.get_capabilities()["expressions"]) if self.display else {"neutral"}

    def decide(self, user: str, client: CompatibleChatClient) -> Decision:
        expressions, actions = self._expressions(), self.actions.available
        messages = [{"role": "system", "content": self._system_prompt(expressions, actions)}]
        messages.extend(self.history[-2 * self.max_history_turns:])
        messages.append({"role": "user", "content": user})
        raw = client.complete(messages)
        decision = parse_decision(raw, expressions, actions, self.reply_max_chars)
        decision = apply_explicit_action_rules(user, decision, actions)
        self.history.extend((
            {"role": "user", "content": user},
            {"role": "assistant", "content": json.dumps({
                "reply": decision.reply, "expression": decision.expression, "action": decision.action,
            }, ensure_ascii=False)},
        ))
        self.history = self.history[-2 * self.max_history_turns:]
        return decision

    def perform(self, decision: Decision):
        ui_epoch = self._next_ui_epoch()
        if self.display:
            try:
                self.display.set_expression(decision.expression)
                # Persistent while TTS is active. Both regions start the same
                # expiry countdown only after playback completes.
                self.display.set_text("top", self.speaking_text, duration=0, alignment="center")
                self.display.set_text("bottom", decision.reply, duration=0)
            except Exception:
                # Display overlay capacity/display faults must not silence the robot.
                log.exception("Display update failed; continuing with speech")
        action_error = []

        def move():
            try:
                self.actions.run(
                    decision.action, decision.angle_deg,
                    bypass_cooldown=decision.explicit_action,
                )
            except Exception as exc:
                action_error.append(str(exc))
                log.exception("Gesture skipped")

        worker = threading.Thread(target=move, name="dialogue-gesture")
        worker.start()
        task = self.speech.speak(decision.reply)
        with self._speech_guard:
            self._speech_task = task
        try:
            result = task.wait(self.speech_config.max_speak_seconds + 5)
        finally:
            with self._speech_guard:
                if self._speech_task is task:
                    self._speech_task = None
        worker.join(10)
        if worker.is_alive():
            log.error("Gesture did not finish within 10 seconds")
        if result.code == Code.CANCELLED:
            self._show_interrupted_listening()
            return result
        if result.code != Code.OK:
            raise RuntimeError(f"TTS failed: {result.message}")
        if self.display:
            try:
                duration = self.spoken_text_duration
                self.display.set_text("top", self.speaking_text, duration=duration, alignment="center")
                self.display.set_text("bottom", decision.reply, duration=duration)
                self._schedule_listening(ui_epoch)
            except Exception:
                log.exception("Failed to apply post-speech text expiry")
        if action_error:
            log.warning("Reply succeeded but gesture failed: %s", action_error[0])
        return result

    def handle(self, user: str, client: CompatibleChatClient) -> bool:
        user = user.strip()
        if not user:
            return True
        print(f"ASR: {user}", flush=True)
        if any(phrase and phrase in user for phrase in self.exit_phrases):
            farewell = Decision("好的，对话测试结束。", "neutral", "none")
            self.perform(farewell)
            self._log_turn(user, farewell)
            return False
        try:
            decision = self.decide(user, client)
            print(f"LLM: {decision}", flush=True)
            result = self.perform(decision)
            self._log_turn(user, decision,
                           "interrupted_by_input" if result.code == Code.CANCELLED else "")
        except Exception as exc:
            log.exception("Dialogue turn failed")
            self._log_turn(user, None, str(exc))
            fallback = Decision("抱歉，在线对话暂时出现了问题，请稍后再试。", "neutral", "none")
            try:
                self.perform(fallback)
            except Exception:
                log.exception("Fallback TTS failed")
        return True

    def run(self, once_text: str = "") -> None:
        client = CompatibleChatClient(self.llm_config)
        self.perform(Decision(self.welcome, "happy" if "happy" in self._expressions() else "neutral", "none"))
        if once_text:
            self.handle(once_text, client)
            return
        print("Listening; say 退出测试 to stop. Ctrl+C also exits.", flush=True)
        while True:
            try:
                text = self.asr_queue.get(timeout=.5)
            except queue.Empty:
                continue
            if not self.handle(text, client):
                return


def main() -> int:
    parser = argparse.ArgumentParser(description="ASR + online LLM + expression/motion + TTS robot test")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("dialogue_robot_config.yaml"))
    parser.add_argument("--no-display", action="store_true", help="Do not open the expression display")
    parser.add_argument("--no-motion", action="store_true", help="Do not open the servo bus")
    parser.add_argument("--no-input", action="store_true", help="Do not open the configured keyboard input")
    parser.add_argument("--once-text", default="", help="Bypass ASR once for API/TTS debugging")
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    args = parser.parse_args()
    logging.basicConfig(level=getattr(logging, args.log_level),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    robot = DialogueRobot(args.config, no_display=args.no_display, no_motion=args.no_motion,
                          no_input=args.no_input)
    try:
        robot.start()
        robot.run(args.once_text)
        return 0
    except KeyboardInterrupt:
        print("\nInterrupted.", flush=True)
        return 130
    finally:
        robot.close()


if __name__ == "__main__":
    raise SystemExit(main())

