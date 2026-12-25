"""Validate a release, optionally comparing each bin to restricted local aggregates."""
import argparse
import csv
import hashlib
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

# Digests of these three published, rounded CSV files with LF endings only.
PUBLIC = {
    "views.csv": "4b6b9d0429da48bdf840e172f8f287a108b2a0d7797446599775c38b4084fb11",
    "bins.csv": "e8422fb67eead43bc73750d40dfcf08cd7a64f4137d8139b592bb8f50fecc883",
    "histograms.csv": "fd0719e2ab83dc241c2c111153a16a9b8c7ccd40103a8d84f556c4aeb36220b9",
}
SIZE = dict(main=64887, extra=3228, orders=68115, early=2407, late=95, member=40794, chain=1083)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(folder, file, header):
    with (folder / file).open(encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        fields = header.split()
        check(next(reader) == fields, "Header mismatch")
        for row in reader:
            check(len(row) == len(fields), "Column count mismatch")
            yield row


def validate(folder):
    check({p.name for p in folder.glob("*.csv")} == set(PUBLIC), "Unexpected or absent CSV")
    codes = defaultdict(set)
    last = {}
    for axis, unit, code, lo, hi in read(folder, "bins.csv", "axis unit code lower upper"):
        check(code not in codes[axis] and unit, "Duplicate category or absent unit")
        if re.fullmatch("b[0-9]{2}", code):
            check(code == f"b{len(codes[axis]):02d}" and last.get(axis, "") == lo, "Gap in bins")
            check(not lo or not hi or Decimal(lo) < Decimal(hi), "Reversed bounds")
            last[axis] = hi
        else:
            check(not lo and not hi and re.fullmatch("[a-z_]+", code), "Invalid category")
        codes[axis].add(code)
    check(not any(last.values()), "Unclosed last interval")

    specs = {}
    for name, population, *axes in read(folder, "views.csv", "view cohort x y z"):
        check(name not in specs and population in SIZE and axes[0], "Invalid view")
        check(all(a in codes or not a for a in axes), "Undefined axis")
        specs[name] = population, axes
    check(len(specs) == 30 and set(SIZE) == {p for p, _ in specs.values()}, "Incomplete views")
    result = defaultdict(dict)
    for name, x, y, z, n in read(folder, "histograms.csv", "view x y z n10"):
        check(name in specs and re.fullmatch("[1-9][0-9]*0", n), "Unknown view or unsafe count")
        dims = (x, y, z)
        if x == "pool":
            check(not y and not z, "Pool has retained dimensions")
        else:
            for axis, code in zip(specs[name][1], dims):
                check(code in codes[axis] | {"na"} if axis else not code, "Unrecognized value")
        key = tuple(c for c in dims if c)
        check(key not in result[name], "Duplicate bin")
        result[name][key] = int(n)
    for name, (population, _) in specs.items():
        check(sum(result[name].values()) == SIZE[population] // 10 * 10, "Denominator mismatch")
    check(result["linkage"][("direct",)] == sum(result["loaded_to_departure"].values()), "R33 member mismatch")
    for file, expected in PUBLIC.items():
        data = (folder / file).read_bytes().replace(b"\r\n", b"\n")
        check(hashlib.sha256(data).hexdigest() == expected, f"{file} differs from this release")
    return specs, result


def restricted_check(r32, r33, specs, result):
    # Share field/bin definitions, independently check the groups BEFORE rounding.
    from build import aggregate
    raw = aggregate(r32, r33)
    check(set(raw) == set(specs), "Unexpected source views")
    for name, cells in raw.items():
        public = result[name]
        check(sum(cells.values()) == SIZE[specs[name][0]], "Source coverage has changed")
        support = Counter()
        for key, n in cells.items():
            if key in public:
                check(n >= 10, "Sparse group exposed")
                support[key] = n
            else:
                support[("pool",)] += n
        check(set(support) == set(public), "Missing or spurious cells")
        for key, n in support.items():
            check(n >= 10 and abs(public[key] - n) < 10, "Unsafe support or rounding")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--r32", type=Path)
    parser.add_argument("--r33", type=Path)
    args = parser.parse_args()
    if bool(args.r32) != bool(args.r33):
        parser.error("Provide both restricted folders or neither")
    specs, result = validate(args.dir)
    print("Public release OK:", len(specs), "views,", sum(map(len, result.values())), "cells")
    if args.r32:
        restricted_check(args.r32, args.r33, specs, result)
        print("Restricted source check OK: every released cell contains at least 10 records before rounding")
