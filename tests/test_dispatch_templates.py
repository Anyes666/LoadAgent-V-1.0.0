"""Strategy workbook headers round-trip through the existing intake parser."""
from io import BytesIO

from openpyxl import load_workbook
import pytest

from test_dispatch_entry import ROOT
from backend import CARGO_HEADERS, VEHICLE_HEADERS, parse, template
from dispatch_inputs import S1_FLAGS


@pytest.mark.parametrize('strategy, extra', [
    ('', []),
    ('S1', [*S1_FLAGS, '仿真报价元']),
    ('COST_NATIVE', ['易碎','允许堆叠','允许旋转','承压状态']),
])
def test_template_round_trip(strategy, extra):
    base = load_workbook(ROOT/'tests/fixtures/dispatch_synthetic_17.xlsx', read_only=True)
    result = load_workbook(BytesIO(template(strategy)))
    try:
        assert result.sheetnames == ['货物到场计划','车辆到场计划','填写说明']
        for sheet, headers in [('货物到场计划',CARGO_HEADERS+extra),('车辆到场计划',VEHICLE_HEADERS)]:
            assert list(next(result[sheet].values)) == headers
            rows = base[sheet].values
            original = next(rows)
            for row in rows:
                values = dict(zip(original,row))
                result[sheet].append([values[h] for h in headers])
        data = BytesIO()
        result.save(data)
    finally:
        base.close()
        result.close()
    parsed = parse(data.getvalue(),'template-round-trip.xlsx')
    assert parsed['can_run']
    assert parsed['source_kind'] == 'USER_IMPORT'
    assert (len(parsed['cargo']), sum(c['quantity'] for c in parsed['cargo']), len(parsed['vehicles'])) == (3,17,1)
    assert set(parsed['cargo'][0]['raw']) == set(CARGO_HEADERS+extra)


def test_unknown_strategy_is_rejected():
    with pytest.raises(ValueError, match='模板策略'):
        template('unknown')
