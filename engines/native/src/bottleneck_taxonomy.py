from src.loadagent._compat import expose as _expose

_target = _expose("src.loadagent.application.diagnostics.bottleneck_taxonomy", globals())
import sys as _sys

_sys.modules[__name__] = _target


def __getattr__(name):
    return getattr(_target, name)
