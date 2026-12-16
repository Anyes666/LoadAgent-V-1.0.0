"""Read F11 report amounts for the frozen development cohort using ticket aliases only."""

from contextlib import closing
from decimal import Decimal, InvalidOperation

import openpyxl

from experiments.linyi_cargo_fit.inputs import check, lines, read, unique
from experiments.linyi_cargo_fit.verify import audit_index
from .batch import ENTERPRISE, FIT, FIT_PIN, ROOT


_COLUMNS = {
    "freightFen": (20, "合计运费"),
    "reportedTicketFen": (31, "单票毛利"),
    "settledLineFen": (44, "结算干线费"),
    "netFreightFen": (40, "净运费"),
}
AMOUNT_SEMANTICS = {
    "freightFen": "票侧登记的合计运费，作收入代理，实收和收入归属待核",
    "reportedTicketFen": "报表原列单票毛利，扣项和计算公式待核",
    "settledLineFen": "报表原列结算干线费，计费范围和付款状态待核",
    "netFreightFen": "报表原列净运费，扣减口径待核",
}


def _fen(value, field):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"F11 {field}金额无效") from None
    check(amount.is_finite(), f"F11 {field}金额无效")
    numerator, denominator = amount.as_integer_ratio()
    cents, remainder = divmod(numerator * 100, denominator)
    check(remainder == 0, f"F11 {field}金额无法精确表示为分")
    return cents


def _read_amounts(source, refs):
    first_col = min(col for col, _ in _COLUMNS.values())
    last_col = max(col for col, _ in _COLUMNS.values())
    by_row = unique(refs.values(), "row")
    result = {}
    with closing(openpyxl.load_workbook(source, read_only=True, data_only=True)) as book:
        sheet = book.worksheets[0]
        check(all(ref["sheet"] == sheet.title for ref in by_row.values()), "F11 金额工作表与来源索引不符")
        rows = sheet.iter_rows(min_row=1, max_row=max(by_row), min_col=first_col,
                               max_col=last_col, values_only=True)
        header = next(rows)
        check(all(header[col - first_col] == label for col, label in _COLUMNS.values()), "F11 金额表头不符")
        for row_num, row in enumerate(rows, 2):
            if row_num in by_row:
                result[by_row[row_num]["ticket"]] = {
                    field: _fen(row[col - first_col], label) for field, (col, label) in _COLUMNS.items()
                }
    check(result.keys() == refs.keys(), "F11 金额读取缺少冻结票")
    return result


def amounts(pin) -> dict[str, dict]:
    """Return F11 amounts in integer fen, preserving source blanks as None.

    AMOUNT_SEMANTICS records the meaning of each field for the controlled ledger.
    """
    fit = read(pin("money_fit_manifest", FIT / "manifest.json", FIT_PIN, "LY-CARGO-FIT-1.2"))
    hashes = fit["data_hash"]
    folder = ROOT.parent / fit["private_output"]
    index = folder / "row_index.jsonl"
    check(index.resolve().is_relative_to(ENTERPRISE.resolve()), "F11 金额来源索引应在受控企业数据目录")
    refs = unique(lines(pin("money_row_index", index, fit["private_hashes"]["row_index.jsonl"])), "ticket")
    check(0 < len(refs) == fit["checks"]["reference_rows"] == fit["checks"]["tickets"]
          and all(ref["workbook"] == "F11" and ref["sha256"] == hashes["F11"]
                  and type(ref["row"]) is int and ref["row"] >= 2 for ref in refs.values()),
          "F11 金额来源索引与冻结批次不符")
    audit_index(refs)

    inventory = pin("money_inventory", ROOT / "research/r32_real_data_audit/Data_Inventory.md",
                    hashes["inventory"], "企业数据源清单")
    files = [line.split("|")[2].strip() for line in inventory.read_text(encoding="utf-8-sig").splitlines()
             if line.startswith("| F11 |") and line.split("|")[2].strip().endswith(".xlsx")]
    check(len(files) == 1, "F11 金额来源应对应一个工作簿")
    source = ENTERPRISE / files[0]
    check(source.resolve().is_relative_to(ENTERPRISE.resolve()), "F11 工作簿应在受控企业数据目录")
    return _read_amounts(pin("money_f11", source, hashes["F11"], "企业运单登记金额"), refs)
