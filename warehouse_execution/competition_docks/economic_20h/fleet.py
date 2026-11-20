"""Four-lane simulation truck specifications and dated, reproducible market estimates."""
from decimal import Decimal, ROUND_HALF_UP

# S1 lane_ly_bj fixture, dimensions in cm. The volume limit also respects the envelope.
TRUCKS = {}
for label, length, kg, rated in (('6.8米',680,10000,50), ('9.6米',960,18000,71),
                                ('13.75米',1375,33000,101), ('17.5米',1750,40000,131)):
    TRUCKS[label] = dict(type=label, length_cm=length, width_cm=245, height_cm=300,
                         max_kg=kg, rated_m3=rated, max_m3=min(rated,length*245*300/1e6))

TARIFF_VERSION = 'LINYI-MARKET-20261119-v1'
ROUTE_KM = {'兰州':1586, '哈尔滨':1705, '沈阳于洪':1141, '长春':1414}
YUAN_PER_KM = {'6.8米':'5.0','9.6米':'6.5','13.75米':'7.6','17.5米':'8.6'}
SOURCES = {
    '车型单价':'https://www.jywl56.cn/wuliu-jisuanqi/',
    '兰州':'https://www.5918656.com/wuliu-linyi-lanzhou/',
    '哈尔滨':'https://www.5918656.com/wuliu-linyi-haerbin/',
    '沈阳于洪':'https://www.hdlt56.cn/linyi/shenyang-20207.html',
    '长春':'https://www.hdlt56.cn/linyi/changchun-20213.html',
}
# Round the whole one-way trip to the nearest 50 yuan, then store integer cents.
QUOTES = {route:{label:int((km*Decimal(rate)/50).quantize(Decimal(1),rounding=ROUND_HALF_UP))*5000
                 for label,rate in YUAN_PER_KM.items()} for route,km in ROUTE_KM.items()}

def truck_for(vehicle_id):
    slot=int(vehicle_id.split('-')[1])-1
    return TRUCKS[tuple(TRUCKS)[slot%len(TRUCKS)]]

def market_terms():
    return dict(version=TARIFF_VERSION,origin='临沂',currency='CNY',kind='仿真估算',
                basis='整车单程，含油费和路桥费，等待费单列。13.75米借用13米高栏单价，17.5米借用平板单价；于洪采用沈阳市线路里程。',
                route_km=ROUTE_KM,yuan_per_km=YUAN_PER_KM,round_to_yuan=50,
                quotes_cents=QUOTES,sources=SOURCES)
