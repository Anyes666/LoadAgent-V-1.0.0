"""Build the self-contained 28-direction walkthrough using repository fixtures."""
import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURES = ROOT / "tests/fixtures/linyi_lane_rules"
OUTPUT = ROOT / "docs/operations/临沂28线业务演练.html"


def build(folder=FIXTURES):
    config = json.loads((folder / "28线规则.json").read_text(encoding="utf-8"))
    fixtures = json.loads((folder / "演练装车样例.json").read_text(encoding="utf-8"))
    lanes = config["lanes"]
    stops = [stop["id"] for lane in lanes for stop in lane["stops"]]
    if not (len({lane["id"] for lane in lanes}) == len(lanes) == 28
            and len(stops) == len(set(stops)) == 46
            and config["warehouse"]["docks"] == 4):
        raise ValueError("Expected 28 directions, 46 distinct handoffs and 4 shared docks")
    if sum(lane["apr"] for lane in lanes) != 3076 or sum(lane["july"] for lane in lanes) != 32103:
        raise ValueError("Historical aggregate counts changed")
    for lane in lanes:
        if (lane["july"] != sum(lane["hours"] or [])
                or lane["apr"] != sum(stop["apr"] for stop in lane["stops"])
                or len(lane["quotes"]) != 4 or min(lane["quotes"]) <= 0):
            raise ValueError(f'Invalid counts or quotes for {lane["id"]}')
    if [vehicle["type"] for vehicle in fixtures["trucks"]] != config["trucks"]:
        raise ValueError("Truck types do not match the configuration")
    payload = json.dumps({"config": config, "fixtures": fixtures}, ensure_ascii=False,
                         allow_nan=False, separators=(",", ":"))
    source = (HERE / "desk.html").read_text(encoding="utf-8")
    for token, value in [
        ("__RULES__", (HERE / "rules.js").read_text(encoding="utf-8")),
        ("__APP__", (HERE / "app.js").read_text(encoding="utf-8")),
        ("__PAYLOAD__", payload.replace("<", r"\u003c")),
    ]:
        if source.count(token) != 1:
            raise ValueError(f"Expected one {token} placeholder")
        source = source.replace(token, value)
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, help="Alternate input and output folder")
    parser.add_argument("--check", action="store_true", help="Compare with the existing HTML without writing")
    args = parser.parse_args()
    target = args.folder / OUTPUT.name if args.folder else OUTPUT
    # Match the original Windows export on every platform.
    data = build(args.folder or FIXTURES).replace("\n", "\r\n").encode("utf-8")
    if args.check:
        if target.read_bytes() != data:
            raise SystemExit("Outdated HTML. Run build.py without --check to rebuild.")
        print("Offline HTML matches the bundled sources and fixtures.")
    else:
        target.write_bytes(data)
        print("Offline HTML rebuilt.")


if __name__ == "__main__":
    main()
