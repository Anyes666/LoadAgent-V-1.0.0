import io
import json
from unittest import TestCase
from unittest.mock import patch

from replay_insights import brief, generate, placement_view


class Source:
    def __init__(self):
        load = dict(cargo_id='goods', physical_id='piece', load_seq=1,
                    placement=dict(vehicle_id='truck', dim_x=100, dim_y=50, dim_z=50))
        self.model = dict(key='RUN-4L02-COST', dataset_id='plan', input_sha='hash', start=0, end=100,
                          scope='FOUR_LANE_EXPERIMENT', params={}, business=dict(strategy='COST', placements=[]),
                          events=[dict(id='E0000001', at=30, kind='START', vehicle_id='one', source_kind='DECISION')],
                          vehicles=[dict(id='one', arrival=0, load_start=30, departure=80, lane='长春',
                                         inner_m=[2,1,1], loads=[load])],
                          cargo=[dict(id='goods', order='order', loaded_at=65, inbound_pieces=[{'physical_id':'piece'}])])
        self.peer = dict(self.model, key='RUN-4L02-S1', business=dict(strategy='S1', placements=[]))

    def facts(self, dataset, key):
        if dataset != 'plan':
            raise ValueError('scope')
        return {'model': {self.model['key']:self.model, self.peer['key']:self.peer}[key]}


class InsightTests(TestCase):
    def setUp(self):
        self.source = Source()

    def test_read_view_gives_legacy_unit_its_record_without_mutating_archive(self):
        projected = placement_view(self.source.model)['business']['placements'][0]
        self.assertEqual((projected['record_id'],projected['physical_id'],projected['vehicle_id']),('goods','piece','one'))
        self.assertEqual(self.source.model['business']['placements'],[])

    def test_compatible_pair_missing_cost_and_incompatible_input(self):
        key=self.source.model['key']
        data,_=brief(self.source,'plan',key,'comparison',peer=self.source.peer['key'])
        self.assertEqual(data['当前方案']['平均等待分钟'],0.5)
        self.assertEqual(data['当前方案']['平均车厢空间利用率百分比'],12.5)
        self.assertIsNone(data['对照方案']['运输与等待费用元'])
        self.source.peer['input_sha']='another'
        with self.assertRaises(ValueError):
            brief(self.source,'plan',key,'comparison',peer=self.source.peer['key'])

    def test_provider_receives_only_brief_and_missing_key_does_not_call_network(self):
        body=dict(dataset_id='plan',key=self.source.model['key'],topic='vehicle',vehicle='one')
        with patch('deepseek_agent.config',return_value={'DEEPSEEK_API_KEY':'','DEEPSEEK_MODEL':'test-model'}), patch('deepseek_agent.request') as provider:
            with self.assertRaisesRegex(ValueError,'尚未配置'):
                generate(self.source,body)
            provider.assert_not_called()
        reply={'choices':[{'finish_reason':'stop','message':{'content':'测试解读'}}]}
        with patch('deepseek_agent.config',return_value={'DEEPSEEK_API_KEY':'test','DEEPSEEK_MODEL':'test-model'}), patch('deepseek_agent.request',return_value=io.BytesIO(json.dumps(reply).encode())) as provider:
            result=generate(self.source,body)
        self.assertEqual(result['text'],'测试解读')
        self.assertEqual(result['evidence'][0]['id'],'E0000001')
        payload=provider.call_args.args[0]
        self.assertEqual(payload['model'],'test-model')
        self.assertNotIn('physical_id',payload['messages'][1]['content'])
