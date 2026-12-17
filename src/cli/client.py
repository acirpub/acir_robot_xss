from abc import ABC, abstractmethod


class RobotClient(ABC):
    def intelligence(self, operation, behavior="", options=None):
        from .errors import CliError
        raise CliError("UNSUPPORTED", "持续行为需要 ROS 2，请将 configs/cli/config.yaml 的 backend 设为 ros2 并启动节点")

    @abstractmethod
    def capabilities(self): ...

    @abstractmethod
    def status(self, module): ...

    @abstractmethod
    def say(self, text, voice="", speed=1, timeout=120): ...

    @abstractmethod
    def listen(self, once=False, timeout=None, callback=print): ...

    @abstractmethod
    def vision_frame(self, timeout=5): ...

    @abstractmethod
    def vision_frames(self, timeout=5): ...

    @abstractmethod
    def set_expression(self, expression): ...

    @abstractmethod
    def set_text(self, region, text, alignment="center"): ...

    @abstractmethod
    def clear_text(self, region="all"): ...

    @abstractmethod
    def gesture(self, name, angle=None, bypass_cooldown=False): ...

    @abstractmethod
    def move_joint(self, name, position_deg, speed_deg_s): ...

    @abstractmethod
    def move_relative(self, name, delta_deg, speed_deg_s): ...

    @abstractmethod
    def joint_status(self): ...

    @abstractmethod
    def input_events(self, key=None, once=False, timeout=None, callback=print): ...

    @abstractmethod
    def close(self): ...

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
