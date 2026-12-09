"""Load the expression and icon catalog without owning display hardware."""

from ..._support import config_values, relative_path


def load_catalog(path):
    """Return resolved expression and icon paths from a catalog YAML file."""
    base, data = config_values(path)
    return {
        kind: {
            name: relative_path(base, value)
            for name, value in data.get(kind, {}).items()
        }
        for kind in ("expressions", "icons")
    }
