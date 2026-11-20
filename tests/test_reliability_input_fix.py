"""Regression checks for service recovery and read-only input compatibility."""
import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import launch
import dispatch_config
from backend import dumps, parse
from loading_service import LoadingService
from test_dispatch_entry import approved_plan
from test_intake import fixture


@pytest.mark.parametrize('api_present,ui_present,starts', [
    (False, False, 2), (True, False, 1), (False, True, 1), (True, True, 0),
])
def test_launcher_recovers_only_missing_services(api_present, ui_present, starts):
    child = Mock()
    child.poll.return_value = None
    child.wait.return_value = 0
    with patch.object(launch, 'service_present', side_effect=[api_present, ui_present]), \
         patch.object(launch, 'resolve_node', return_value={'exe':'node', 'version':'24.18.0'}), \
         patch.object(launch.subprocess, 'Popen', return_value=child) as spawn, \
         patch.object(launch, 'wait_ready', return_value='ok'), \
         patch.object(launch.time, 'sleep', side_effect=KeyboardInterrupt):
        assert launch.main(open_browser=False) == 0
    assert spawn.call_count == starts
    commands = [call.args[0] for call in spawn.call_args_list]
    assert sum(str(launch.ROOT/'backend.py') in command for command in commands) == int(not api_present)
    assert sum(str(launch.ROOT/'node_modules/vite/bin/vite.js') in command for command in commands) == int(not ui_present)
    assert child.terminate.call_count == starts


@pytest.mark.parametrize('changes', [
    {'app':'another-app'}, {'workspace_root':str(Path(launch.ROOT).parent)},
    {'runtime_root':str(launch.ROOT/'other-runtime')}, {'workspace_root':None}, {'workspace_root':''},
])
def test_launcher_rejects_unowned_service(changes):
    identity = dict(app='showcase-ui01', workspace_root=str(launch.ROOT), runtime_root=str(launch.ROOT/'runtime'))
    identity.update(changes)
    response = BytesIO(json.dumps(identity).encode())
    with patch.object(launch.socket, 'socket') as socket, patch.object(launch, 'urlopen', return_value=response):
        socket.return_value.__enter__.return_value.connect_ex.return_value = 0
        with pytest.raises(SystemExit, match='归属校验失败'):
            launch.service_present(8612, 'api')


def test_compatibility_uses_equal_confirmation_and_preserves_plan():
    plan = approved_plan()
    original = deepcopy(plan)
    result = dispatch_config.compatibility(plan)
    s1 = next(row for row in result['strategies'] if row['strategy_id']=='S1')
    assert s1['available']
    assert s1['reference_economics_confirmation_required']
    assert plan == original
    assert result['dataset_sha256'] == plan['sha256']


def test_compatibility_accepts_persisted_datetime_form():
    plan = json.loads(dumps(parse(fixture(), 'input.xlsx')))
    result = dispatch_config.compatibility(plan)
    assert len(result['strategies']) == 3
    assert all(isinstance(row['issues'], list) for row in result['strategies'])


def test_capacity_projection_distinguishes_declared_geometry_and_effective():
    plan = json.loads(dumps(parse(fixture(), 'input.xlsx')))
    src = plan['vehicles'][0]
    src['volume'] = src['raw']['最大容积立方米'] = 20
    result = LoadingService(None, None).project_vehicle('DS-test', 'PREVIEW-DS-test', src, plan, None)
    vehicle = result['vehicle']
    assert vehicle['max_volume'] == 20
    assert vehicle['declared_max_volume'] == 20
    assert vehicle['geometry_volume'] == 30
    assert vehicle['effective_volume'] == 20
    src['volume'] = src['raw']['最大容积立方米'] = 30.1
    result = LoadingService(None, None).project_vehicle('DS-test', 'PREVIEW-DS-test', src, plan, None)
    assert result['vehicle']['max_volume'] == 30.1
    assert result['vehicle']['effective_volume'] == 30
