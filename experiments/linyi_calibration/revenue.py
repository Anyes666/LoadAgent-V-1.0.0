"""Read-only F11 revenue reconciliation for the frozen template cohort."""

from collections import defaultdict

from experiments.linyi_cargo_fit.inputs import check, read, unique
from experiments.linyi_operations.income import DEDUCT, FEE_FIELDS, PAY, STATUS, TICKET, _rows
from experiments.linyi_warehouse.batch import ROOT, digest
from experiments.linyi_warehouse.money import _fen
from experiments.linyi_warehouse.road import INVENTORY, _registration_clock


FIELDS = (*TICKET, "货到打卡", "接货费", "现垫垫付费", "欠垫垫付费")
PATHS = ("ORDINARY", "SPECIAL", "EXTERNAL", "BLOCKED")
RETURNS = ("现返", "欠返")
BACK = ("送货费", "结算外转费")
FRONT_BACK = ("前端支出", "后端支出")


def _pin(_alias, path, expected, _origin):
    check(digest(path) == expected, "F11 原表哈希与冻结身份不符")
    return path


def _records(by_id, index):
    spec = unique(read(ROOT / INVENTORY), "source")["F11"]
    sha = spec["sha256"]
    check(by_id and by_id.keys() == index.keys(), "F11 模板与来源索引不一致")
    check(all(ref["source"] == "F11" and ref["source_sha256"] == sha
              and type(ref["row"]) is int and ref["row"] >= 2 for ref in index.values()),
          "F11 来源索引不符")
    keys_by_row = {ref["row"]: key for key, ref in index.items()}
    check(len(keys_by_row) == len(index), "F11 来源行重复")

    values, statuses = {}, defaultdict(list)
    fields = (*FIELDS, "开单时间", "结算状态")
    for row, _, raw in _rows(_pin, {"F11": spec}, {"F11": sha}, "F11", "运单号", fields):
        if row not in keys_by_row:
            continue
        key = keys_by_row[row]
        opened = _registration_clock(raw["开单时间"])
        check(opened is not None and opened.microsecond == 0
              and opened.hour * 3600 + opened.minute * 60 + opened.second == index[key]["opened_s"],
              "F11 开单时刻与冻结来源索引不符")
        fees = {field: _fen(raw[field], field) for field in FIELDS}
        for label in ("合计运费", "净运费"):
            archived = by_id[key][FEE_FIELDS[label]]
            check(type(archived) is int and fees[label] == archived, "F11 冻结模板金额不符 " + label)
        status = raw["结算状态"]
        check(status in STATUS, "F11 结算状态超出已知枚举")
        values[key] = fees
        statuses[status].append(fees)
    check(values.keys() == by_id.keys(), "F11 缺少冻结来源行")
    return sha, values, statuses


def _totals(rows, fields):
    result = {}
    for field in fields:
        amounts = [row[field] for row in rows if row[field] is not None]
        result[field] = dict(n=len(amounts), nonzero=sum(a != 0 for a in amounts),
                             negative=sum(a < 0 for a in amounts), sum_fen=sum(amounts) if amounts else None)
    return result


def _comparison(rows, target, components, base=None, *, required=(), require_component=False):
    """Assess one proposed identity and count informative rows and missing target cells."""
    n = exact = less = greater = residual = 0
    active = active_comparable = active_exact = active_missing_target = 0
    for row in rows:
        has_amount = any(row[field] not in (None, 0) for field in components)
        active += has_amount
        if row[target] is None:
            active_missing_target += has_amount
            continue
        if (base is not None and row[base] is None) or any(row[field] is None for field in required):
            continue
        if require_component and all(row[field] is None for field in components):
            continue
        parts = sum(row[field] or 0 for field in components)
        rhs = parts if base is None else row[base] - parts
        diff = row[target] - rhs
        n += 1
        exact += diff == 0
        less += diff < 0
        greater += diff > 0
        residual += diff
        active_comparable += has_amount
        active_exact += has_amount and diff == 0
    return dict(n=n, exact=exact, lhs_less=less, lhs_greater=greater, residual_fen=residual if n else None,
                nonzero_components=active, nonzero_components_comparable=active_comparable,
                nonzero_components_exact=active_exact, lhs_missing_with_nonzero_components=active_missing_target)


def _identities(rows):
    delivery = ("送货费",)
    line = ("结算干线费",)
    checks = {
        "合计运费＝现付＋到付＋回付＋月结＋货款扣": ("合计运费", PAY, None, ()),
        "净运费＝合计运费－现返－欠返－送货费－结算外转费": ("净运费", DEDUCT, "合计运费", ()),
        "净运费＝合计运费－前端支出－后端支出": ("净运费", FRONT_BACK, "合计运费", ()),
        "前端支出＝现返＋欠返": ("前端支出", RETURNS, None, ()),
        "前端支出＝现返＋欠返＋接货费": ("前端支出", (*RETURNS, "接货费"), None, ()),
        "后端支出＝送货费＋结算外转费": ("后端支出", BACK, None, ()),
        "后端支出＝结算干线费＋结算外转费＋结算送货费": (
            "后端支出", (*line, "结算外转费", "结算送货费"), None, line),
        "结算送货费＝送货费": ("结算送货费", delivery, None, delivery),
        "结算干线费＝净运费": ("结算干线费", (), "净运费", ()),
        "单票毛利＝合计运费－结算干线费": ("单票毛利", line, "合计运费", line),
        "单票毛利＝净运费－结算干线费": ("单票毛利", line, "净运费", line),
        "单票毛利＝合计运费－前端支出－后端支出": ("单票毛利", FRONT_BACK, "合计运费", ()),
        "单票毛利＝净运费－前端支出－后端支出": ("单票毛利", FRONT_BACK, "净运费", ()),
        "单票毛利＝合计运费－送货费－后端支出": ("单票毛利", ("送货费", "后端支出"), "合计运费", ()),
    }
    return {label: _comparison(rows, target, components, base, required=required, require_component=target == "合计运费")
            for label, (target, components, base, required) in checks.items()}


def _disposition_totals(by_id, values):
    paths = {path: [] for path in PATHS}
    blocked = {"HARD_ISOLATION": [], "OTHER": []}
    for key, template in by_id.items():
        path, hard = template["path"], template["hard"]
        check(path in paths and type(hard) is bool and (not hard or path == "BLOCKED"), "F11 模板处置类别无效")
        paths[path].append(values[key])
        if path == "BLOCKED":
            blocked["HARD_ISOLATION" if hard else "OTHER"].append(values[key])

    def summarize(groups):
        return {group: dict(n=len(rows), amounts=_totals(rows, FEE_FIELDS)) for group, rows in groups.items()}

    return summarize(paths), summarize(blocked)


def audit(templates, index):
    """Return anonymous aggregates and controlled per-template original fees in integer fen."""
    by_id = unique(templates)
    sha, private, statuses = _records(by_id, index)
    rows = list(private.values())
    dispositions, blocked = _disposition_totals(by_id, private)
    public = dict(
        source="F11", source_sha256=sha, n=len(rows), unit="fen",
        amounts=_totals(rows, FIELDS), identities=_identities(rows),
        by_disposition=dispositions, blocked_breakdown=blocked,
        by_settlement_status={status: dict(n=len(statuses[status]),
                                           amounts=_totals(statuses[status], ("合计运费", "净运费")))
                              for status in STATUS},
        interpretation=[
            "金额对应冻结模板的原表登记值。处置组使用模板标签，用于比较费用基数，实际离场及企业实收仍须验证。",
            "付款分项勾稽合计运费，代收货款单列。票上付款方式和结算状态不足以确认企业实收、收款主体或收益归属。",
            "采用登记净运费作为收入代理时，利用逐票勾稽核对已扣的现返、欠返、送货费及结算外转费，避免再次扣除同一历史项目。",
            "前端支出与返款、后端支出与送货费及结算外转费存在账项重叠。结算送货费另列，已有观测不足以确认其归属和能否增量计费。",
            "单票毛利和结算干线费为不同的报表字段。单票毛利公式、结算干线费的付款对象及其与拟采购服务的对应关系待核。",
            "F11 未列独立手续费或对应拟采购服务的付款凭证。历史结算外转费可保留为同口径量级对照，新服务采购成本须由报价或合同确认。",
            "空白金额在私有账中保留为空。候选等式求和仅累计登记分项，并单列缺失和非零分项计数。",
        ],
    )
    return public, private
