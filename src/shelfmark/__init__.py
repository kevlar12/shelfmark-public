"""shelfmark: a personal catalogue of physical books."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("shelfmark")          # from pyproject.toml: the one place to change it
except PackageNotFoundError:                     # running from a source folder without installing
    __version__ = "0.0.0"
