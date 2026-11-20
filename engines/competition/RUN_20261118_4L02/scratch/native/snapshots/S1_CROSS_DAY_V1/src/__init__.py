"""Historical ``src`` namespace forwarding lazily to ``src.loadagent``."""

from importlib import import_module


_target = import_module("src.loadagent")
__all__ = list(getattr(_target, "__all__", ()))
__version__ = _target.__version__


def __getattr__(name):
    return getattr(_target, name)


def __dir__():
    return sorted({*globals(), *__all__})
