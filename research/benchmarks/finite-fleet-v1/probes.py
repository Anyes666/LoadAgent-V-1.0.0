"""Exercise integrity and semantic rejection in clean temporary directories."""

from copy import deepcopy
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent


def selected_world(data):
    return data["worlds"]["L2"]["arms"]["normal"]


def event(data, kind):
    return next(row for row in selected_world(data)["events"] if row["kind"] == kind)


def break_return(data):
    rows = selected_world(data)["events"]
    rows.remove(next(e for e in rows if e["kind"] == "VEHICLE_RETURN" and e["vehicle_id"] == "V1-02"))


def break_cost(data):
    event(data, "COST_BOOKED")["amount_cents"] += 1
    selected_world(data)["costs"][0]["amount_cents"] += 1


def break_future(data):
    quotes = selected_world(data)["pre_reveal_quotes"]
    quotes[0]["public_open_ready_ids"].append("B2")


def break_terminal(data):
    selected_world(data)["fleet_terminal"]["V1-02"]["cycle"] += 1


def break_first(data):
    selected_world(data)["first"]["selected_vehicle"] = "V4-02"


def break_ready(data):
    seen = next(e for e in selected_world(data)["events"] if e["kind"] == "ORDER_READY" and e["order_id"] == "B2")
    seen["pieces"] -= 1


def break_hu(data):
    event(data, "CARGO_PLACED")["kg"] -= 1


def semantic_probes(data, recount, invalid):
    checks = (
        ("lost_return_then_rebook", break_return, "call before return"),
        ("agreed_but_wrong_cash_event_and_csv", break_cost, "cash events"),
        ("future_visible_too_soon", break_future, "unknown order appeared"),
        ("terminal_cycle_forged", break_terminal, "terminal market roster"),
        ("first_action_vehicle_forged", break_first, "chosen option outside"),
        ("readiness_amount_forged", break_ready, "duplicate or mistimed READY"),
        ("placed_weight_forged", break_hu, "HU physical figures"),
    )
    verified = {}
    for label, change, expected in checks:
        altered = deepcopy(data)
        change(altered)
        try:
            recount(altered)
        except invalid as error:
            if expected not in str(error):
                raise RuntimeError(f"{label} raised an unexpected error: {error}") from error
            verified[label] = str(error)
        else:
            raise RuntimeError(f"{label} was not rejected")
    return verified


def integrity_probe():
    with TemporaryDirectory(prefix="finite-fleet-probe-") as temp:
        dest = Path(temp)
        for line in (HERE / "PAYLOAD.sha256").read_text(encoding="utf-8").splitlines():
            _, name = line.split("  ", 1)
            shutil.copyfile(HERE / name, dest / name)
        shutil.copyfile(HERE / "PAYLOAD.sha256", dest / "PAYLOAD.sha256")
        with (dest / "ledger.json").open("ab") as file:
            file.write(b" ")
        result = subprocess.run([sys.executable, "-I", "-S", "-B", "recount.py"], cwd=dest, capture_output=True, text=True, check=False)
        if result.returncode != 1 or "payload SHA-256 mismatch: ledger.json" not in result.stderr:
            raise RuntimeError("tampered ledger did not fail at the integrity gate")
        return {"exit_code": result.returncode, "stderr": result.stderr.strip()}


def main():
    module = runpy.run_path(str(HERE / "recount.py"))
    module["verify_package"](HERE)
    data = json.loads((HERE / "ledger.json").read_text(encoding="utf-8"))
    print(json.dumps({"status": "PROBES_PASS", "semantic": semantic_probes(data, module["recount"], module["Invalid"]),
                      "integrity": integrity_probe()}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
