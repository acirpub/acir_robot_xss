"""Lifecycle of explicitly registered behaviors. No ROS or hardware ownership."""
from dataclasses import asdict

from .config import overlay


class BehaviorManager:
    """Control operations must be serialized by the host (one ROS callback group)."""

    def __init__(self, specs, factories, *, shared_resources=None, loaders=None):
        unknown = set(specs) - set(factories)
        if unknown:
            raise ValueError(f"Unregistered behaviors: {sorted(unknown)}")
        self.specs = specs
        self._factories = factories
        self._loaders = loaders or {}
        # Only hosts that actually arbitrate the writes can opt in to sharing.
        self._shared = shared_resources or {}
        self._running = {}
        self._errors = {}
        for name, spec in specs.items():
            for key in ("available", "auto_start"):
                if type(spec.get(key, False)) is not bool:
                    raise ValueError(f"{name}.{key} must be a boolean")

    def _spec(self, name):
        if name not in self.specs:
            raise ValueError(f"Unknown behavior: {name}")
        return self.specs[name]

    def status(self, name=""):
        if not name:
            return {key: self.status(key) for key in self.specs}
        spec = self._spec(name)
        if name in self._running:
            data = asdict(self._running[name].get_status())
        else:
            error = self._errors.get(name, "")
            data = dict(state="ERROR" if error else "DISABLED", enabled=False,
                        paused=False, last_error=error)
        return dict(behavior=name, available=spec.get("available", True), **data)

    def configuration(self, name):
        spec = self._spec(name)
        instance = self._running.get(name)
        if instance is not None:
            return asdict(instance.config)
        return asdict(self._loaders[name](spec))

    def control(self, name, command, options=None):
        spec = self._spec(name)
        instance = self._running.get(name)
        if options is not None and not isinstance(options, dict):
            raise ValueError("Expected configuration mapping")
        if options and command not in ("enable", "configure"):
            raise ValueError(f"{command} does not accept options")
        if (options or command == "reset") and name not in self._loaders:
            raise ValueError(f"{name} does not support configuration")
        if name == "face_follow" and options and {"enabled", "yaw_joint", "pitch_joint"} & options.keys():
            raise ValueError("Enable via lifecycle commands. Joint bindings belong in the robot YAML")
        if command in ("configure", "reset"):
            if instance is None:
                raise ValueError(f"Enable {name} first")
            if command == "configure" and not options:
                raise ValueError("No settings supplied")
            config = (self._loaders[name](spec) if command == "reset"
                      else overlay(instance.config, options))
            instance.configure(config)
        elif command == "disable":
            if instance is not None:
                instance.disable()
                instance.close()
                del self._running[name]
            self._errors.pop(name, None)
        elif command == "enable":
            if not spec.get("available", True):
                raise ValueError(f"{name} is unavailable by configuration")
            if instance is not None and instance.get_status().state == "ERROR":
                self.control(name, "disable")
                instance = None
            if instance is not None and options:
                raise ValueError(f"{name} is already enabled. Use configure to change settings")
            if instance is None:
                for other in self._running:
                    overlap = set(spec.get("resources", ())).intersection(self.specs[other].get("resources", ()))
                    if overlap.difference(self._shared.get(frozenset((other, name)), ())):
                        raise RuntimeError(f"Resource in use by {other}")
                try:
                    settings = spec
                    if name in self._loaders:
                        settings = overlay(self._loaders[name](spec), options or {})
                    instance = self._factories[name](settings)
                    try:
                        instance.start()
                    except Exception:
                        instance.close()
                        raise
                except Exception as exc:
                    self._errors[name] = str(exc)
                    raise
                self._running[name] = instance
                self._errors.pop(name, None)
        elif command in ("pause", "resume"):
            if instance is None:
                raise ValueError(f"Enable {name} first")
            if command == "pause":
                instance.pause()
            elif instance.get_status().paused:
                instance.resume()
        else:
            raise ValueError(f"Unknown behavior command: {command}")
        return self.status(name)

    def close(self):
        for name in list(self._running):
            self.control(name, "disable")
