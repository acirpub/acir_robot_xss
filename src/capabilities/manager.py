"""Optional in-process host. Multi-application ownership belongs to a server."""
import threading


class CapabilityManager:
    def __init__(self):
        self._instances = {}
        self._lock = threading.RLock()

    def register(self, name, capability):
        with self._lock:
            if name in self._instances or capability in self._instances.values():
                raise ValueError(f"Capability already registered: {name}")
            self._instances[name] = capability
        return capability

    def get(self, name):
        with self._lock:
            return self._instances[name]

    def start(self):
        results = {}
        with self._lock:
            for name, module in self._instances.items():
                try:
                    module.start(); results[name] = None
                except Exception as exc:
                    results[name] = exc
        return results

    def close(self):
        errors = {}
        with self._lock:
            for name, module in reversed(tuple(self._instances.items())):
                try:
                    module.close()
                except Exception as exc:
                    errors[name] = exc
        if errors:
            raise RuntimeError(f"Some capabilities did not close: {errors}")
