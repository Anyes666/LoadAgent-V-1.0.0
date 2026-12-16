"""Final consumer tests, independent of AnyLogic and of the Python event model."""
import pytest
from experiments.linyi_operations.recount import dates,verify_cargo

ROW={'到场估计':'2026-04-01 03:01:00','模拟扫描':'2026-04-01 03:01:01',
     '到场起算期限':'2026-04-03 03:01:00','扫描起算期限':'2026-04-03 03:01:01',
     '实际罚款分':'','客户交付':'','车次':'T0','外部接收完成':'','终态分流':'AUTO','适用拦截':'否','情景':'RETURN',
     '到场至离场秒':'172801','扫描至离场秒':'172800','到场按时':'否','扫描按时':'是',
     '离场':'2026-04-03 03:01:01','点':'P','单元数':'1','件数':'2','登记克':'452',
     '假设附重克':'382','合计运费分':'198','净运费分':'97'}
ITEM={'研究票号':'C','车次':'T0','件数':'2','起件':'1','止件':'2','登记克':'452','附重克':'382'}
VEHICLE={'票号列表':'C','票数':'1','单元列表':'C.1','单元数':'1','离场':ROW['离场'],'交接点':'P',
    '货重克':'452','载具克':'382','辅件克':'0','总重克':'834','限重克':'900','外廓立方毫米':'8',
    '限容立方毫米':'9','合计运费分':'198','净运费分':'97','实际车费分':'','报表单车毛利分':'',
    '实际签收':'','实发':'否','齐货':'2026-04-02 00:00:00','门检完成':'2026-04-02 00:00:10',
    '倒车开始':'2026-04-02 00:00:15','车等货秒':'0','货等车秒':'10','等月台秒':'5','月台服务秒':'97246'}


def test_exactly_48_hours_and_one_second_late():
    start,end=dates(ROW)
    assert end-start==172801


@pytest.mark.parametrize('field,value',[('扫描按时','否'),('到场按时','是'),('适用拦截','是'),('实际罚款分','0'),
                                       ('车次',''),('客户交付','否'),('离场','2026-04-03 03:01:00')])
def test_wrong_dates_or_invented_observations(field,value):
    with pytest.raises(ValueError):
        dates({**ROW,field:value})


def verify(row=ROW,unit=ITEM,vehicle=VEHICLE):
    verify_cargo({('RETURN','C'):row},{('RETURN','C.1'):unit},{('RETURN','T0'):vehicle})


def test_join_across_three_csv_files():
    verify()


@pytest.mark.parametrize('field,value',[('货等车秒','9'),('等月台秒','6'),('货重克','451'),
                       ('净运费分','98'),('报表单车毛利分','0'),('实发','是'),('交接点','Q'),('实际车费分','0')])
def test_wrong_join_or_cost(field,value):
    with pytest.raises(ValueError):
        verify(vehicle={**VEHICLE,field:value})


def test_piece_range_must_start_at_one():
    with pytest.raises(ValueError):
        verify(unit={**ITEM,'起件':'2','止件':'3'})
