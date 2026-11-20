import hashlib, sqlite3, sys, tempfile, unittest
from io import BytesIO
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import Store,parse,template
from openpyxl import load_workbook

def fixture(order='000001',bad=False):
    wb=load_workbook(BytesIO(template()))
    wb['货物到场计划'].append([order,'C0001','W0001','测试线','辽宁省','2025-07-01 07:04:39',10,8,1,1,1,'synthetic','普通货物','UNKNOWN',None])
    wb['车辆到场计划'].append(['V0001','测试车型','测试线','2025-07-01 08:00:01',10000,30,6,2.5,2])
    if bad: wb['车辆到场计划']['D2']=None
    stream=BytesIO();wb.save(stream);return stream.getvalue()

class IntakeTests(unittest.TestCase):
    def test_filename_does_not_establish_enterprise_provenance(self):
        p=parse(fixture(),'SIM-27D-4LANE.xlsx')
        self.assertEqual(p['source_kind'],'USER_IMPORT')
        self.assertEqual(p['source_label'],'用户导入')
    def test_units_time_unknown(self):
        p=parse(fixture(),'A.xlsx');self.assertTrue(p['can_run']);c=p['cargo'][0]
        self.assertEqual(c['order'],'000001');self.assertEqual(c['weight'],80);self.assertEqual(c['volume'],10)
        self.assertEqual(c['arrival'],'2025-07-01T07:04:39+08:00');self.assertIsNone(c['historical_freight_yuan'])
        self.assertEqual(c['requirements'],'UNKNOWN')
    def test_validation_and_missing_vehicle(self):
        p=parse(fixture(bad=True),'A.xlsx');self.assertFalse(p['can_run'])
        self.assertTrue(any(i['field']=='到场时间' and i['severity']=='错误' for i in p['issues']))
        wb=load_workbook(BytesIO(fixture()));del wb['车辆到场计划'];s=BytesIO();wb.save(s)
        p=parse(s.getvalue(),'cargo.xlsx');self.assertEqual(p['vehicles'],[]);self.assertFalse(p['can_run'])
    def test_versions_isolation_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'test.sqlite3');data=fixture();a=store.save(parse(data,'A.xlsx'),data)
            with self.assertRaises(ValueError): store.save(parse(data,'A.xlsx'),data)
            self.assertEqual(store.save(parse(data,'A.xlsx'),data,'existing')['dataset_id'],a['dataset_id'])
            b=store.save(parse(data,'A.xlsx'),data,'new');self.assertNotEqual(a['dataset_id'],b['dataset_id'])
            run=store.create_run(a['dataset_id']);self.assertEqual(run['status'],'未开始')
            with store.db() as db:
                snapshot=db.execute('SELECT payload,sha FROM run_input_snapshot').fetchone()
                self.assertEqual(hashlib.sha256(snapshot[0].encode()).hexdigest(),snapshot[1])
                with self.assertRaises(sqlite3.IntegrityError): db.execute('UPDATE run_input_snapshot SET payload=?',('{}',))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM imported_order').fetchone()[0],2)
            restored=Store(store.path);self.assertEqual(len(restored.datasets()),2);self.assertEqual(restored.get(a['dataset_id'])['cargo'],a['cargo'])
    def test_duplicate_and_invalid_values(self):
        wb=load_workbook(BytesIO(fixture()));ws=wb['货物到场计划'];ws.append([c.value for c in ws[2]]);ws['G3']=0;ws['H3']=-3;ws['F3']='tomorrow';s=BytesIO();wb.save(s)
        p=parse(s.getvalue(),'invalid.xlsx');self.assertFalse(p['can_run'])
        self.assertTrue({'数量','单件重量千克','到场时间','订单号','货物ID'} <= {i['field'] for i in p['issues'] if i['severity']=='错误'})

if __name__=='__main__': unittest.main()
