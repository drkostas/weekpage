from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("weekpage")      # one number, the one in pyproject.toml
except PackageNotFoundError:               # run from a checkout that was never installed
    __version__ = "0"
