"""Export the same P1 ledger returned by the cost preview API."""
from io import BytesIO
import json
from openpyxl import Workbook
from openpyxl.styles import Font
from archive_exports import csv_bytes, table
from cost_social_fleet import calculate, read_snapshot

LABELS = {'transport': '运输', 'vehicle_wait': '车辆等待', 'forklift': '叉车', 'labor': '人工',
          'carrier': '载具', 'material': '包材', 'packing_labor': '前置包装人工', 'cancellation': '取消', 'rescue': '救援'}


def ledger_rows(result):
    rows = []
    for task in result['tasks']:
        for stage in ('estimated', 'committed', 'actual'):
            if stage == 'committed':
                entries = [{'component_id': 'transport', 'amount_cents': task[stage]['quote_cents'], 'status': task[stage]['status']}]
            else:
                entries = task[stage]['items']
            for entry in entries:
                rows.append({'运输任务': task['task_id'], '车辆': task['vehicle_id'], '车型': task['vehicle_type'],
                             '阶段': stage, '费用项': LABELS[entry['component_id']], '状态': entry['status'],
                             '金额（分）': entry['amount_cents'], '工时（秒）': entry.get('seconds'),
                             '说明': entry.get('reason') or (task['estimated']['label'] if stage == 'estimated' else ''),
                             '输入哈希': result['identity']['input_snapshot_hash'], '结果哈希': result['result_hash']})
    return rows


def export(payload, kind, expected_hash=None):
    result = read_snapshot(payload) if payload.get('schema') == 'social-fleet-cost-result-v1' else calculate(payload)
    if expected_hash and expected_hash != result['result_hash']:
        raise ValueError('输入或费用版本已变化，请重新核算后导出')
    rows = ledger_rows(result)
    if kind == 'json':
        return json.dumps(result, ensure_ascii=False, indent=2).encode('utf-8'), 'application/json; charset=utf-8'
    if kind == 'csv':
        return csv_bytes(rows), 'text/csv; charset=utf-8'
    metadata = [{'字段': key, '值': value} for key, value in {**result['identity'], **result['actual_summary'], 'result_hash': result['result_hash']}.items()]
    orders = [{'订单': oid, **order} for oid, order in result['orders'].items()]
    sheets = [('费用明细', rows), ('资源工时', result['resource_intervals']), ('订单期限', orders), ('身份与汇总', metadata)]
    if kind == 'html':
        bits = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>社会运力费用核算</title><style>body{font-family:system-ui;padding:24px;color:#243f62}table{border-collapse:collapse;width:100%;font-size:12px}td,th{border:1px solid #ccd5df;padding:8px;text-align:left;overflow-wrap:anywhere}th{background:#edf3fc}</style><h1>社会运力费用核算</h1><p>仿真参数 · 金额单位为人民币分 · 三阶段账本</p>']
        for title, records in sheets:
            columns = list(dict.fromkeys(key for record in records for key in record))
            bits.extend(['<h2>' + title + '</h2>', table(records, columns)])
        return ''.join(bits).encode('utf-8'), 'text/html; charset=utf-8'
    if kind == 'xlsx':
        workbook = Workbook()
        workbook.remove(workbook.active)
        for title, records in sheets:
            sheet = workbook.create_sheet(title)
            columns = list(dict.fromkeys(key for record in records for key in record)) or ['说明']
            sheet.append(columns)
            for record in records:
                values = [record.get(key) for key in columns]
                sheet.append([json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in values])
                for cell in sheet[sheet.max_row]:
                    if isinstance(cell.value, str):
                        cell.data_type = 's'
            sheet.freeze_panes = 'A2'
            for cell in sheet[1]:
                cell.font = Font(bold=True)
                sheet.column_dimensions[cell.column_letter].width = 25
        output = BytesIO()
        workbook.save(output)
        return output.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    raise ValueError('导出格式请选择json、csv、xlsx或html')
