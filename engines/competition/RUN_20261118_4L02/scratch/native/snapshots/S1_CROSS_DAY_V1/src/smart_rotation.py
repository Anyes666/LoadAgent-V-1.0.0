from src.loadagent._compat import expose as _expose

_target = _expose("src.loadagent.legacy.smart_rotation", globals())
import sys as _sys

_sys.modules[__name__] = _target


def __getattr__(name):
    return getattr(_target, name)


if __name__ == "__main__":
    _main = getattr(_target, "main", None)
    if callable(_main):
        raise SystemExit(_main())
