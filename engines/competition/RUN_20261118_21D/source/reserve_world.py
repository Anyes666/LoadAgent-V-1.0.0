"""Launch the reserve candidate with the original, unchanged shared-world CLI and DES."""
from pathlib import Path
from types import FunctionType, SimpleNamespace

import shared_sim


def main():
    import reserve_policy

    def load_policy(name):
        if name!="cost_policy":
            raise ValueError("Use shared_sim.py for the original S1 reference.")
        return reserve_policy

    def write_metadata(path, value):
        if path.name=="config.json":
            assert value["policy_sha256"]==shared_sim.file_hash(reserve_policy.__file__)
            domain=Path(value["native_root"])/"snapshots/COST_NATIVE_V2/v2-native/src/loadagent/domain"
            value=dict(value,strategy_identity=reserve_policy.IDENTITY,
                       runner_sha256=shared_sim.file_hash(__file__),runner="reserve_world.py",
                       native_pricing_sha256=shared_sim.file_hash(domain/"cost_decision.py"),
                       native_evaluator_sha256=shared_sim.file_hash(domain/"task_responsibility.py"),
                       base_cost_sha256=shared_sim.file_hash(Path(__file__).with_name("cost_policy.py")),
                       rule_reference_sha256=shared_sim.file_hash(Path(__file__).with_name("s1_policy.py")))
        return shared_sim.write_json(path,value)

    # Only the CLI's strategy lookup and config writer differ. The World class,
    # original module globals and every physical event handler remain identical.
    original=shared_sim.main
    bindings=dict(original.__globals__,importlib=SimpleNamespace(import_module=load_policy),
                  write_json=write_metadata)
    FunctionType(original.__code__,bindings,original.__name__)()


if __name__=="__main__":
    main()
