from dataclasses import dataclass

from .client_factory import create_client


@dataclass
class CliContext:
    args: object
    _client: object = None

    @property
    def client(self):
        if self._client is None:
            self._client = create_client()
        return self._client

    def close(self):
        if self._client is not None:
            self._client.close()
            self._client = None


def create_context(args):
    return CliContext(args=args)
