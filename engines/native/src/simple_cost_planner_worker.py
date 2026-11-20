from src.loadagent._compat import expose as _expose

_target = _expose("src.loadagent.application.simple_cost_planner_worker", globals())
import sys as _sys

_sys.modules[__name__] = _target


def __getattr__(name):
    return getattr(_target, name)


if __name__ == "__main__":
    raise SystemExit(_target.main())
