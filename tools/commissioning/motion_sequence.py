"""Explicit sequential joint commissioning; never runs at import time.

The caller opens Motion and checks for legacy owners. Every joint is exercised
alone, then returned before the next joint. Uses the configured stop policy.
"""
import math
import time

ORDER = ("head_yaw", "head_pitch", "left_arm_swing", "left_arm_point",
         "right_arm_swing", "right_arm_point")
LABELS = {"head_yaw": "头部左右旋转", "head_pitch": "头部上下俯仰",
          "left_arm_swing": "左臂前后摆动", "left_arm_point": "左臂水平抬起/放下",
          "right_arm_swing": "右臂前后摆动", "right_arm_point": "右臂水平抬起/放下"}


def initialize_all_homes(motion, config, *, head_speed_deg=50, arm_speed_deg=80,
                         timeout=10, target_factory=None, checkpoint=None, emit=print):
    """Move every configured joint sequentially to its logical home.

    This only sends ordinary position commands. It does not write the physical
    servo origin. Position precision is recorded but deliberately not used as
    a pass/fail condition in this hardware demonstration.
    """
    if target_factory is None:
        from acir_robot_xss.capabilities import JointTarget
        target_factory = JointTarget
    if not math.isfinite(head_speed_deg) or not 1 <= head_speed_deg <= 50:
        raise ValueError("Head initialization speed must be 1..50 degrees/second")
    if not math.isfinite(arm_speed_deg) or not 1 <= arm_speed_deg <= 80:
        raise ValueError("Arm initialization speed must be 1..80 degrees/second")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Initialization timeout must be positive and finite")

    selected = select_joints(config)
    summary = {"success": True, "order": [joint.name for joint in selected], "joints": []}

    def record(stage, value):
        if checkpoint:
            checkpoint(stage, value)

    def status(name):
        return next(item for item in motion.get_status() if item.name == name)

    record("home_initialization_start", summary)
    for index, joint in enumerate(selected, 1):
        home = getattr(joint, "home_position", 0.)
        if not joint.min_position <= home <= joint.max_position:
            raise ValueError(f"Logical home outside configured limits: {joint.name}")
        requested = arm_speed_deg if joint.name.startswith(("left_arm_", "right_arm_")) else head_speed_deg
        speed = min(math.radians(requested), joint.max_velocity)
        item = {"name": joint.name, "servo_id": joint.servo_id,
                "home_deg": math.degrees(home), "speed_deg_s": math.degrees(speed),
                "success": False}
        summary["joints"].append(item)
        emit(f"[初始化 {index}/{len(selected)}] {joint.name} → 逻辑零位 {item['home_deg']:.2f}°", flush=True)
        deadline = time.monotonic() + min(5., timeout)
        while True:
            before = status(joint.name)
            if before.position_valid and before.state not in {"ERROR", "OFFLINE", "MOVING"}:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(f"No valid initialization feedback: {joint.name} ({before.state})")
            time.sleep(.05)
        item["actual_start_deg"] = math.degrees(before.position)
        if abs(before.position - home) <= joint.tolerance:
            item.update(success=True, command_sent=False, actual_end_deg=item["actual_start_deg"])
            record("home_joint_finished", item)
            continue
        result = motion.set_positions([target_factory(joint.name, home, speed)])
        if int(result.code) != 0:
            raise RuntimeError(f"Home command failed for {joint.name}: {result.message}")
        item["command_sent"] = True
        move_deadline = time.monotonic() + min(timeout, abs(before.position - home) / speed + 2.)
        stopped = False
        try:
            while time.monotonic() < move_deadline:
                current = status(joint.name)
                if not current.position_valid or current.state in {"ERROR", "OFFLINE"}:
                    raise RuntimeError(f"Initialization feedback failed: {joint.name} ({current.state})")
                if current.state == "IDLE":
                    stopped = True
                    break
                time.sleep(.05)
        finally:
            if not stopped:
                stop_result = motion.stop([joint.name])
                if int(stop_result.code) != 0:
                    raise RuntimeError(f"Initialization stop failed for {joint.name}: {stop_result.message}")
        final = status(joint.name)
        item.update(success=True,
                    actual_end_deg=math.degrees(final.position) if final.position_valid else None)
        record("home_joint_finished", item)
    record("home_initialization_finished", summary)
    return summary


def select_joints(config, names=None):
    configured = {j.name: j for j in config.joints}
    if names is not None:
        names = tuple(names)
        if not names or len(set(names)) != len(names) or any(n not in configured for n in names):
            raise ValueError("--joints must contain unique configured names")
        return [configured[n] for n in names]
    return [configured[n] for n in ORDER if n in configured]


def choose_positions(joint, actual, delta, *, enforce_start_limit=True):
    """Keep both goals inside the configured limits, never silently clip motion."""
    if not math.isfinite(actual):
        raise ValueError(f"Invalid actual position: {joint.name}")
    baseline = min(joint.max_position, max(joint.min_position, actual))
    # A measured -0.1 degree at a nominal 0-degree point limit can be quantization.
    # Record the original value separately and return to the nearest legal bound.
    if enforce_start_limit and abs(baseline-actual) > joint.tolerance:
        raise ValueError(f"Actual position outside configured range: {joint.name}; inspect before moving")
    preferred = -1 if joint.name == "head_pitch" or joint.name == "head_yaw" and baseline > 0 else 1
    for sign in (preferred, -preferred):
        target = baseline + sign * delta
        if joint.min_position <= target <= joint.max_position:
            return baseline, target
    raise ValueError(f"No room for requested excursion: {joint.name}")


def run_joint_sequence(motion, config, *, names=None, delta_deg=30, arm_delta_deg=30, speed_deg=None,
                       head_speed_deg=50, arm_speed_deg=80,
                       pause=2, timeout=8, target_factory=None, checkpoint=None, emit=print, announce=None,
                       verify_position=True, enforce_start_limit=True):
    selected = select_joints(config, names)
    if not selected:
        raise ValueError("No configured joints selected")
    if not math.isfinite(delta_deg) or not 0 < delta_deg <= 30:
        raise ValueError("Head excursion must be >0 and <=30 degrees")
    if not math.isfinite(arm_delta_deg) or not 0 < arm_delta_deg <= 30:
        raise ValueError("Arm excursion must be >0 and <=30 degrees")
    if not math.isfinite(head_speed_deg) or not 1 <= head_speed_deg <= 50:
        raise ValueError("Head commissioning speed must be 1..50 degrees/second")
    if not math.isfinite(arm_speed_deg) or not 1 <= arm_speed_deg <= 80:
        raise ValueError("Arm commissioning speed must be 1..80 degrees/second")
    if speed_deg is not None and (not math.isfinite(speed_deg) or speed_deg < 1):
        raise ValueError("Common speed override must be positive, finite and >=1")
    if not math.isfinite(pause) or not 0 <= pause <= 30 or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Invalid pause/timeout")
    deltas = {j.name: math.radians(arm_delta_deg if j.name.startswith(("left_arm_", "right_arm_")) else delta_deg)
              for j in selected}
    speeds = {j.name: math.radians(speed_deg if speed_deg is not None else
                arm_speed_deg if j.name.startswith(("left_arm_", "right_arm_")) else head_speed_deg) for j in selected}
    for joint in selected:
        if deltas[joint.name] <= joint.tolerance:
            raise ValueError(f"Excursion must exceed position tolerance: {joint.name}")
        speed_limit = 80 if joint.name.startswith(("left_arm_", "right_arm_")) else 50
        if speeds[joint.name] > math.radians(speed_limit) or speeds[joint.name] > joint.max_velocity:
            raise ValueError(f"Requested speed exceeds configured limit: {joint.name}")
    if target_factory is None:
        from acir_robot_xss.capabilities import JointTarget
        target_factory = JointTarget
    summary = {"success": True, "order": [j.name for j in selected], "joints": [], "aborted": False}

    def record(stage, value):
        if checkpoint:
            checkpoint(stage, value)

    def status(name):
        return next(s for s in motion.get_status() if s.name == name)

    def execute(name, position):
        if not verify_position:
            # Demonstration test: retain limits/feedback/stop policy, skip precision acceptance.
            current = status(name)
            if not current.position_valid or current.state in {"ERROR", "OFFLINE"}:
                raise RuntimeError(f"Invalid feedback before command: {name}")
            result = motion.set_positions([target_factory(name, position, speeds[name])])
            if int(result.code) != 0:
                return result
            try:
                deadline = time.monotonic() + abs(position-current.position)/speeds[name] + 2
                while time.monotonic() < deadline:
                    current = status(name)
                    if not current.position_valid or current.state in {"ERROR", "OFFLINE"}:
                        raise RuntimeError(f"Feedback/communication failed during motion: {name}")
                    time.sleep(.05)
            finally:
                stopped = motion.stop([name])
            return stopped
        task = motion.move([target_factory(name, position, speeds[name])], timeout=timeout)
        try:
            return task.wait(timeout+2)
        except BaseException:
            task.cancel()
            try:
                task.wait(3)
            except Exception:
                pass
            raise

    record("sequence_start", summary)
    for index, joint in enumerate(selected, 1):
        item = {"name": joint.name, "servo_id": joint.servo_id, "success": False}
        summary["joints"].append(item)
        emit(f"[{index}/{len(selected)}] {joint.name} / {LABELS.get(joint.name, joint.name)} / ID {joint.servo_id}", flush=True)
        try:
            if announce is not None:
                # No motion has started. If playback fails, abort this sequence.
                announce(f"接下来测试{LABELS.get(joint.name,joint.name)}，幅度{math.degrees(deltas[joint.name]):g}度，"
                         f"速度每秒{math.degrees(speeds[joint.name]):g}度，完成后返回原位。")
            deadline = time.monotonic()+5
            while True:
                before = status(joint.name)
                if before.position_valid and before.state != "ERROR":
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"No valid fresh feedback: {joint.name}")
                time.sleep(.05)
            baseline, target = choose_positions(
                joint, before.position, deltas[joint.name], enforce_start_limit=enforce_start_limit
            )
            item.update(actual_start_deg=math.degrees(before.position), return_target_deg=math.degrees(baseline),
                        outbound_target_deg=math.degrees(target), excursion_deg=math.degrees(deltas[joint.name]),
                        speed_deg=math.degrees(speeds[joint.name]), stop_mode=joint.stop_mode)
            record("joint_start", item)
            emit(f"  实测 {item['actual_start_deg']:.2f}° → 目标 {item['outbound_target_deg']:.2f}° → 返回 {item['return_target_deg']:.2f}°", flush=True)
            outbound = returned = None
            try:
                outbound = execute(joint.name, target)
                item["outbound"] = outbound
                item["after_outbound"] = status(joint.name)
                record("joint_outbound", item)
                if int(outbound.code) == 0:
                    time.sleep(pause)
            finally:
                # No return on Ctrl+C: cancellation must stop, not initiate a new move.
                import sys
                interrupted = isinstance(sys.exc_info()[1], (KeyboardInterrupt, SystemExit))
                current = status(joint.name)
                if not interrupted and current.position_valid and current.state not in {"ERROR", "OFFLINE", "MOVING"}:
                    returned = execute(joint.name, baseline)
                    item["return"] = returned
                    item["after_return"] = status(joint.name)
                    record("joint_return", item)
            if outbound is None or int(outbound.code) != 0:
                raise RuntimeError(f"Outbound failed: {outbound}")
            if returned is None or int(returned.code) != 0:
                raise RuntimeError(f"Return failed: {returned}; sequence halted")
            item["success"] = True
            item["position_verified"] = verify_position
            emit(f"  完成：返回实测 {math.degrees(item['after_return'].position):.2f}°；精确校验={verify_position}", flush=True)
            if announce is not None:
                announce(f"{LABELS.get(joint.name,joint.name)}动作测试已完成，请现场人员观察动作是否正常。")
            time.sleep(pause)
        except BaseException as exc:
            item["error"] = str(exc) or type(exc).__name__
            summary["success"], summary["aborted"] = False, True
            summary["not_tested"] = [j.name for j in selected[index:]]
            record("sequence_aborted", summary)
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            emit(f"  FAIL：{item['error']}；后续关节未执行。", flush=True)
            break
        finally:
            record("joint_finished", item)
    record("sequence_finished", summary)
    return summary
