"""Server-rendered inspection page for a recorded, read-only simulation snapshot."""
from collections import Counter
from html import escape
from urllib.parse import urlencode

from .replay import BASE, HU_LABEL, query

VIEW = BASE + "/view"
COST_NAMES = {"procurement": "运输采购", "booking": "采购预约", "stop": "网点停靠", "loading": "始发装车",
              "unloading": "网点卸货", "origin_wait": "始发车辆等待", "node_wait": "网点车辆等待",
              "overflow": "场外候位", "split": "额外拆批", "late": "超期", "exception": "异常处置",
              "rework": "返工作业", "cancel": "取消预约"}
POLICIES = {"never": "整票同车", "necessary": "仅必要时拆分", "allowed": "允许按 HU 拆分"}
ALLOCS = {"LOCK": "已预约", "CANCEL": "已撤销", "DEPART": "已离场", "HANDOFF": "已交接", "EXCEPTION": "异常结案"}
PURPOSES = {"purchase": "采购名额", "origin_load_or_failed_attempt": "始发装车或试装", "yard_queue": "车辆候位",
            "node_unload": "网点卸货"}
STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f6f7f6;color:#182d30;font:15px/1.55 Inter,"Microsoft YaHei UI","Microsoft YaHei",sans-serif}
main{max-width:1240px;margin:auto;padding:32px clamp(12px,3vw,42px) 80px}header{border-bottom:2px solid #244e52;padding-bottom:12px}
h1{font-size:clamp(27px,4vw,39px);line-height:1.18;margin:4px 0 12px}h2{font-size:22px;margin:30px 0 9px}h3{font-size:17px;margin:18px 0 8px}
p{margin:8px 0;color:#3a5154}a{color:#155c65;text-underline-offset:3px}a:focus-visible,input:focus-visible,select:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid #da7c2b;outline-offset:2px}
.controls{display:flex;flex-wrap:wrap;gap:14px;align-items:end;margin:16px 0}label{display:grid;gap:3px;font-size:14px;font-weight:600}
button,select,input{min-height:38px;border:1px solid #718287;border-radius:5px;padding:6px 10px;background:white;font:inherit;color:inherit;max-width:100%}
button{background:#21565c;color:white;border-color:#21565c;cursor:pointer}input{width:9.8em}.table{overflow:auto;background:white;border:1px solid #d4dddc;border-radius:5px}
table{border-collapse:collapse;width:100%;text-align:left;font-size:14px}th,td{padding:8px 10px;border-bottom:1px solid #dae1df;vertical-align:top}th{background:#e7edeb}
tr:last-child td{border-bottom:0}td{overflow-wrap:anywhere}summary{cursor:pointer;color:#164d53;padding:10px 0;font-weight:600}
.cards{display:flex;gap:26px;flex-wrap:wrap;margin:18px 0}.cards div{border-left:3px solid #427a77;padding-left:10px}.cards strong{font-size:22px;display:block}
details.trip{border-top:1px solid #c5d1cf}.muted{color:#51686b}.ids{font-family:ui-monospace,Consolas,monospace;font-size:13px}
@media(max-width:640px){main{padding-top:18px}.controls{gap:8px}.table th,.table td{padding:6px}.cards{gap:12px}select{max-width:86vw}}
"""


def html(value):
    return escape("—" if value is None else str(value), quote=True)


def money(cents):
    num = int(cents)
    yuan, fen = divmod(abs(num), 100)
    return f"{'-' if num < 0 else ''}{yuan:,}.{fen:02d}"


def join(values):
    return "、".join(str(v) for v in values) or "—"


def table(headers, rows, empty="该时点暂无记录"):
    cells = ["<tr>" + "".join("<td>" + html(x) + "</td>" for x in row) + "</tr>" for row in rows]
    if not cells:
        return "<p>" + html(empty) + "</p>"
    return ('<div class="table" tabindex="0"><table><thead><tr>' +
            "".join('<th scope="col">' + html(x) + "</th>" for x in headers) +
            "</tr></thead><tbody>" + "".join(cells) + "</tbody></table></div>")


def select(name, label, options, selected=None):
    choices = []
    for value, text in options:
        chosen = " selected" if value == selected else ""
        choices.append(f'<option value="{html(value)}"{chosen}>{html(text)}</option>')
    return f'<label>{html(label)}<select name="{html(name)}">' + "".join(choices) + "</select></label>"


def _trip(plan):
    observed = plan["observed"]
    times = observed.get("times", {})
    checks = plan["planning_checks"]
    actual = {s["node"]: s for s in plan["observed_stops"]}
    stops = []
    for stop in checks["stops"]:
        node = stop["node"]
        done = actual.get(node, {})
        state = done.get("after_unload", {})
        stops.append((node, join(stop["unloaded"]), done.get("NODE_ARRIVE"), done.get("UNLOAD_START"),
                      done.get("UNLOAD_END"), join(state["remaining"]) if state else None, state.get("mass_kg")))
    layout = {p["id"]: p for p in plan["placements"]}
    boxes = []
    for index, hid in enumerate(checks["load_sequence"], 1):
        p = layout[hid]
        point = " / ".join(f"{p[k]:.2f}" for k in ("x", "y", "z"))
        size = " × ".join(f"{p[k]:g}" for k in ("l", "w", "h"))
        boxes.append((index, hid, point, size, "是" if p.get("rotated") else "否"))
    summary = f"{plan['trip_id']} · {plan['line']} · {plan['vehicle_id']} · {observed.get('status', '已预约')}"
    detail = [f'<details class="trip"><summary>{html(summary)}</summary>',
              table(["月台", "预约", "预计到场", "实际到场", "开装", "离场", "车次结案"],
                    [(plan["dock"], plan["book"], plan["eta"], times.get("TRUCK_ARRIVE"), times.get("LOAD_START"),
                      times.get("DEPART"), times.get("TRIP_CLOSE") or times.get("CANCEL"))]),
              "<h3>停靠与卸序</h3>",
              table(["目标网点", "规划卸货顺序", "实际到达", "开始卸货", "卸货完成", "卸后余货", "余载 kg"], stops),
              '<details><summary>预约时的装车顺序与坐标</summary>',
              table(["步序", "HU", "车尾原点 x / y / z（mm）", "外廓（mm）", "水平旋转"], boxes), "</details>"]
    if observed.get("reason"):
        detail.append("<p>处置原因 " + html(observed["reason"]) + "</p>")
    detail.append("</details>")
    return "".join(detail)


def _page(data, params):
    lines = data["lines"]
    costs = data["costs"]
    m = data["minute"]
    orders = data["orders"]
    text_time = "完整轨迹" if m is None else f"截至第 {m} 分钟"
    controls = (f'<form method="get" action="{VIEW}" class="controls"><input type="hidden" name="case" value="{html(data["case"])}">' +
                select("line", "专线", [("", "全部专线")] + [(k, k) for k in data["line_choices"]], params.get("line") or "") +
                f'<label>仿真分钟<input name="at" type="number" min="0" step="1" placeholder="完整轨迹" value="{html(m if m is not None else "")}"></label>' +
                '<button type="submit">查看该时点</button></form>')
    path = html(BASE + "?" + urlencode({k: params[k] for k in ("case", "line", "at") if params.get(k)}))
    output = [controls, f'<p>{html(data["method"])} · {html(text_time)} · <a href="{path}">查看 JSON 及事件明细</a></p>',
              '<section class="cards" aria-label="当前范围合计">']
    for label, value in (("待运 HU", sum(len(s["available"]) for s in lines)), ("累计预约车次", len(data["plans"])),
                         ("整单已交接", sum(o["completion"] is not None for o in orders)),
                         ("已入账应付（元）", money(data["cash_cents"]))):
        output.append(f"<div>{html(label)}<strong>{html(value)}</strong></div>")
    output.extend(["</section><h2>专线与待运货物</h2>",
                   table(["专线 / 月台", "合法站序", "已观测 HU 状态", "当前可选 HU"],
                         [(f"{r['line']} / {r['dock']}", join(r["nodes"]), join(f"{k} {v}" for k, v in r["counts"].items()),
                           join(r["available"])) for r in lines]),
                   "<h2>订单余量与拆批</h2>",
                   table(["原订单", "目标网点", "拆批规则", "申报 HU", "已交接 HU", "尚欠 HU", "交接截止分钟", "整单交接分钟"],
                         [(o["order_id"], o["target"], POLICIES.get(o["split_policy"], o["split_policy"]), o["total_hus"],
                           o["handed_hus"], o["remaining_hus"], o["due"], (o["completion"] or {}).get("at")) for o in orders]),
                   "<details><summary>各票已观测实物与尚未出现的申报数量</summary>",
                   table(["原订单", "已见 HU", "申报尚未出现 HU 数", "各件当前状态"],
                         [(o["order_id"], o["visible_hus"], o["unseen_hus"],
                           join(f"{h} {HU_LABEL[state]}" for h, state in o["hu_states"].items())) for o in orders]),
                   "</details><details><summary>原订单、车次与 HU 分配明细</summary>",
                   table(["原订单", "车次", "履约子任务 HU / 最近动作"],
                         [(o["order_id"], trip, join(f"{h} {ALLOCS.get(action, action)}" for h, action in states.items()))
                          for o in orders for trip, states in o["trip_allocations"].items()]), "</details>",
                   "<h2>车次与装卸计划</h2>"])
    output.extend(_trip(plan) for plan in data["plans"])
    if not data["plans"]:
        output.append("<p>尚未预约车次</p>")
    output.extend(["<h2>资源预约</h2><p>起止为已登记的资源时段，未来时段表示预约。采购名额实际释放后才显示终止时间。</p>",
                   table(["车次", "资源", "用途", "登记分钟", "开始", "终止"],
                         [(s["trip_id"], s["resource"], PURPOSES.get(s["purpose"], s["purpose"]), s["recorded"], s["start"], s["end"])
                          for s in data["resource_intervals"]]), "<h2>应付费用</h2>"])
    totals = Counter()
    for row in costs:
        totals[row["category"]] += int(row["amount_cents"])
    output.append(table(["费用分项", "金额（元）"], [(COST_NAMES.get(k, k), money(v)) for k,v in totals.items()]))
    output.extend(["<details><summary>逐项计价与入账时点</summary>",
                   table(["费用对象", "分项", "计费起止", "数量", "单价（分）", "金额（元）", "入账分钟"],
                         [(c["object_id"], COST_NAMES.get(c["category"], c["category"]), f"{c['start']} – {c['end']}",
                           c["quantity"], c["unit_rate_cents"], money(c["amount_cents"]), c["posted_at"]) for c in costs]),
                   "</details><h2>待核验条件</h2><ul>" + "".join("<li>" + html(s) + "</li>" for s in data["verification_limits"]) + "</ul>"])
    return "".join(output)


def render(params, directory=None):
    catalog = query({}, directory)
    pieces = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
              '<meta name="viewport" content="width=device-width,initial-scale=1"><title>联合优化仿真回放 · LoadAgent</title>',
              '<style>' + STYLE + '</style></head><body><main><header><h1>联合优化仿真回放</h1></header>']
    if not catalog["enabled"]:
        pieces.append("<p>本实例未启用研究回放。</p>")
    elif not catalog["cases"]:
        pieces.append("<p>该批次尚无可回放的成功轨迹。</p>")
    else:
        items = [(v["case"], f"{v['case']} · {v['method']}") for v in catalog["cases"]]
        pieces.extend([f'<form method="get" action="{VIEW}" class="controls">',
                       select("case", "轨迹", items, params.get("case")), '<button type="submit">打开轨迹</button></form>'])
        if params.get("case"):
            pieces.append(_page(query(params, directory), params))
    pieces.append("</main></body></html>")
    return "".join(pieces).encode("utf-8")
