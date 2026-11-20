"""Small compatibility bridge used while public imports converge on ``src.loadagent``."""

from importlib import import_module


def expose(module_name: str, namespace: dict) -> object:
    target = import_module(module_name)
    for name in dir(target):
        if name not in {"__name__", "__loader__", "__package__", "__spec__"}:
            namespace.setdefault(name, getattr(target, name))
    return target
