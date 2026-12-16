"""Vector diagrams driven by C1 aggregates. Nothing from the confidential identifier map."""
from experiments.linyi_operations.figures import Figure,INK,TEXT,TEAL,BLUE,AMBER,RULE,PALE,SNOW,SAND
from .archive import check

DARK='#163E52'
PLUM='#765184'
GRAY='#566F7F'
LIGHT='#E7EFF7'
NAMES={'BRIDGE':'新仓参照','TRACE':'窄口径','CHECK':'条件复量','GENERIC':'宽泛补证',
       'SEPARATE':'分源包车','TWELVE':'半日关单','STRETCH':'长形件','BUFFER':'半场地'}
BASES={'declared':'登记体积','envelope':'装后外廓','mass':'含具质量','floor':'净地板占用',
       'block':'整段纵深','binding':'三者取大'}
CODES=('01-admission','02-cartons','03-custody','04-contract','05-conditions','06-bound')


class Graph(Figure):
    def save(self,folder,i,note):
        self.line(30,self.h-55,1090,self.h-55,RULE,1)
        self.text(32,self.h-22,note,16,TEXT)
        self.text(1088,self.h-22,'LY-SVC-1.0 · C1',15,TEXT,600,'end')
        path=folder/(CODES[i-1]+'.svg')
        with path.open('x',encoding='utf8',newline='\n') as out:
            out.write('\n'.join([*self.data,'</svg>'])+'\n')

    def label(self,x,y,w,h,title,extra,color=TEAL,bg=PALE):
        self.box(x,y,w,h,bg,7)
        self.box(x,y,5,h,color,2)
        self.text(x+18,y+31,title,20,color,700)
        self.text(x+18,y+59,extra,16,INK)

    def dot(self,x,y,r,color):
        self.data.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}"/>')


def admission(out,d):
    x=d['cargo']['CHECK']['decision']
    eligible=sum(x[k] for k in ('TOTE','LOOSE','SKID'))
    special=sum(x[k] for k in ('SHAPE','AMBIGUOUS','PALLET_WORD','CASE_WORD','OTHER_BAG'))
    other=sum(x.values())-special-x['GENERIC']-x['ISOLATE']
    f=Graph(1,'未解析的登记票如何进入仓内作业','条件复量  /  互斥去向  /  票',619)
    f.label(34,244,186,79,f'原组  {sum(x.values()):,}','整票保留',DARK,SNOW)
    for i,(title,detail,col,bg) in enumerate([
            (f'隔离  {x["ISOLATE"]}','风险提示，单独交接',AMBER,SAND),
            (f'待补证  {x["GENERIC"]}','宽泛名称，保留未知',TEXT,SNOW),
            (f'专项复核  {special}','货形、包装和语义歧义',TEXT,SNOW),
            (f'假设可复量  {other}','逐票试算件重、尺寸及装具',TEAL,PALE)]):
        y=107+109*i
        f.arrow(f'M 220 283 H 261 V {y+39} H 309')
        f.label(312,y,274,79,title,detail,col,bg)
    for i,(title,detail,col,bg) in enumerate([
         (f'复核组托  {x["SKID"]}','571 托，固有朝向按层码放',TEAL,PALE),
         (f'原封散件  {x["LOOSE"]}','213 箱，逐箱进厢，形成 113 列',TEAL,PALE),
         (f'周转箱  {x["TOTE"]}','30 箱，闭盖后组成 13 列',TEAL,PALE),
         (f'工程检查未过  {other-eligible}','件重、外廓、密度、库存或整票限制',AMBER,SAND)]):
        y=107+109*i
        f.arrow(f'M 586 473 H 646 V {y+39} H 706')
        f.label(709,y,380,79,title,detail,col,bg)
    f.text(34,549,f'共 {eligible} 票按条件发运，{sum(x.values())-eligible} 票移交。移交后不再分摊至已发车。',18,DARK,600)
    f.save(out,1,'每票按首个阻断原因计一次。复量及包装形态来自情景假设，真实件形仍待确认。')


def carton(out,d):
    s=d['example']
    f=Graph(2,'一列三箱怎样完成三次进厢','模型实例  /  侧视示意  /  毫米、秒',619)
    f.text(34,113,'备货按列，接驳按箱。下层放稳后再送下一箱，最后一箱交出后释放相应占位。',18,TEXT)
    colors=[TEAL,BLUE,PLUM]
    for j in range(3):
        x=33+358*j;bot=310
        f.box(x,139,330,205,SNOW,8)
        f.text(x+17,171,'第 '+str(j+1)+' 箱',19,DARK,700)
        f.line(x+13,bot,x+315,bot,TEXT,2)
        f.box(x+214,bot-5,86,5,AMBER,1)
        base=bot-5-j*32
        for i in range(j):
            f.box(x+218,bot-5-(i+1)*32,78,31,colors[i],2)
            f.text(x+257,bot-5-i*32-9,str(i+1),16,'#fff',600,'middle')
        f.box(x+32,bot-40,49,29,GRAY,4)
        for p in (43,71):
            f.dot(x+p,bot-9,8,DARK)
        f.box(x+80,base-52,7,bot-base+46,DARK)
        f.box(x+87,base-11,82,4,DARK)
        f.box(x+91,base-42,78,31,colors[j],3)
        f.text(x+130,base-20,str(j+1),16,'#fff',600,'middle')
        f.arrow(f'M {x+175} {base-28} H {x+258} V {base-2}')
        f.text(x+165,333,f'箱底落位  {s["boxes"][j]["z"]} mm',16,INK,600,'middle')
    f.text(34,380,'原生时钟',17,DARK,700)
    for x,k,c in [(206,'对位',AMBER),(357,'承托交接',BLUE),(551,'进厢、落放与返回',TEAL)]:
        f.box(x,366,19,14,c,2);f.text(x+27,380,k,16,TEXT)
    f.text(811,380,'本例无额外排队',16,TEXT)
    end=s['duration']
    for i,b in enumerate(s['boxes']):
        y=405+46*i
        f.text(36,y+20,'第 '+str(i+1)+' 箱',17,DARK)
        f.box(153,y,824,26,'#F6F8F9',2)
        for j,(a,z) in enumerate(b['intervals']):
            f.box(153+824*a/end,y,824*(z-a)/end,26,(AMBER,BLUE,TEAL)[j],2)
        f.text(1080,y+19,str(b['intervals'][-1][-1])+' s',17,TEXT,600,'end')
    f.save(out,2,'右端数字为自首次对位起累计到本箱返回的秒数。图形不按比例，图中不含叉具抽离空间校核。')


def custody(out,d):
    rows=d['snap']['CHECK']['cuts']
    f=Graph(3,'同一批货在四个时点的去向','全体 1,399 票  /  自研究日零时起',583)
    colors=[GRAY,BLUE,AMBER,TEAL]
    for i,label in enumerate(['场外未收','仓内待办','外部已接手','仓门已离场']):
        x=199+i*219
        f.box(x,105,18,16,colors[i],3);f.text(x+26,119,label,17,INK,600)
    for j,(k,row) in enumerate(rows.items()):
        y=156+63*j
        label=k[:-1]+' 小时' if k!='last' else '清场'
        f.text(33,y+27,label,19,DARK,700)
        x=165
        for i,name in enumerate(('outsideAwaitingAdmission','insidePending','externalHandoff','normallyExited')):
            n=row['counts'][name]
            if n:
                w=n*917/1399
                f.box(x,y,w,41,colors[i],2)
                f.text(x+w/2,y+27,f'{n:,}',18,'#fff',650,'middle');x+=w
        check(abs(x-1082)<.001,'day balance')
    f.line(32,410,1088,410,RULE,1)
    f.text(34,447,'第 72 小时',20,INK,700)
    loc=rows['72h']['clocks']
    left=loc['estimatedArrival']['overdue']['pending']
    right=loc['simulatedScanStart']['overdue']['pending']
    f.text(189,447,f'在仓待办中，按估计到场已超时 {left} 票，按模拟扫描已超时 {right} 票。',19,DARK,600)
    f.text(189,488,'两种口径只更换起算点。外部已接手的货物不再占位，也没有正常离场。',17,TEXT)
    f.save(out,3,'仅有一天的新增需求。清场继续消化原队列，不追加后续日期的订单。')

def contracts(out,d):
    f=Graph(4,'哪一方承担整车目标','同一批货只能确认一次收入  /  示意',613)
    for x,label in [(52,'合同结构'),(324,'资金流'),(855,'判定对象')]:
        f.text(x,116,label,17,TEXT,650)
    for j,labels in enumerate([('独占整车','自有需求承担车费','货权方','运力方','支付车费 C','货权经营方','每车毛利及贡献'),
                                 ('同车跨源','以 A 经营为例','B 方','A 方','支付舱位款 p','A 方与 B 方','A 承担车费和毛利目标'),
                                 ('外部购位','两组作为一个买方','本批买方','外部承运人','支付购位款 q','只有买方可算','外部收入及余舱未证实')]):
        y=143+j*129
        f.box(30,y,1060,108,SNOW,7)
        f.text(51,y+42,labels[0],21,INK,700)
        f.text(51,y+76,labels[1],16,TEXT)
        f.box(291,y+28,139,52,PALE,5)
        f.text(360,y+61,labels[2],18,TEAL,700,'middle')
        f.arrow(f'M 439 {y+60} H 629')
        f.text(535,y+43,labels[4],17,INK,500,'middle')
        f.box(639,y+28,143,52,LIGHT,5)
        f.text(710,y+61,labels[3],18,BLUE,700,'middle')
        f.text(854,y+43,labels[5],20,AMBER if j==2 else INK,600)
        f.text(854,y+76,labels[6],16,TEXT)
    f.save(out,4,'同车内部价款在合并账抵销。向外采购时，买方余额为正仍缺少卖方毛利、合同与装载证据。')


def conditions(out,d):
    f=Graph(5,'不同作业规则下的准时票数与发车次数','同一批订单  /  每行一次确定性回放',666)
    for x,label,c in [(32,'情景',TEXT),(223,'发运票',INK),(340,'扫描准时票',TEAL),(515,'到场准时票',BLUE),
                      (714,'车次',AMBER),(954,'整车初筛票',DARK)]:
        f.text(x,118,label,17,c,650)
    for x in (280,471,664,868):
        f.line(x,133,x,578,RULE,1)
    for i,(k,r) in enumerate(d['reports'].items()):
        y=155+54*i
        q=r['base'];b=r['finance']['netFreightFen']['A']['mid']
        if k=='CHECK':
            f.box(28,y-18,1059,49,PALE,4)
        f.text(35,y+11,NAMES[k],18,INK,650 if k=='CHECK' else 500)
        f.text(259,y+11,str(q['shipped']),19,DARK,600,'end')
        for x,value,maximum,c,w in [(299,q['onTimeS'],400,TEAL,119),(487,q['onTimeA'],400,BLUE,119),
                                    (680,q['trips'],180,AMBER,129),(882,b['eligibleBills'],400,DARK,137)]:
            f.box(x,y-5,w,15,'#E2E9EC',2)
            if value:
                f.box(x,y-5,w*value/maximum,15,c,2)
            f.text(x+w+46,y+10,str(value),18,c,650,'end')
    f.text(33,588,'整车初筛要求同车所有票从模拟扫描起 48 小时内离场，同时通过末态质心投影。',17,TEXT)
    f.save(out,5,'各列条长独立缩放。准时和初筛上限 400 票，车次上限 180。不同货形条件会改变发运集合。')


def resources(out,d):
    f=Graph(6,'经营资金能够支撑几辆车','同一参考车费 7,300 元  /  每车目标 3,000 元',588)
    front=d['relaxed']['frontiers']
    sets=[('459 票按点直发','已发单元，净地板单层',front['sent']['stop']['single']),
          ('459 票跨线合并','保留单元，取消线路和点限制',front['sent']['pool']['single']),
          ('1,399 票跨线合并','已发不变，其余理想填充',d['cert']['mixed']['pool'])]
    for x,label,c in [(313,'至少需要',DARK),(548,'净运费可支撑上限',TEAL),(834,'合计运费可支撑上限',AMBER)]:
        f.box(x,105,19,16,c,2);f.text(x+27,119,label,17,c,600)
    for i,(title,extra,block) in enumerate(sets):
        y=151+120*i
        f.text(36,y+34,title,20,INK,650)
        f.text(36,y+66,extra,16,TEXT)
        cash=[block[x]['quotes']['mid']['fundableVehicles'] for x in ('netFreightFen','freightFen')]
        for j,(n,col) in enumerate(zip([block['netFreightFen']['requiredVehicles'],*cash],[DARK,TEAL,AMBER])):
            x=319;z=y+j*29;w=17*n
            f.box(x,z,680,19,SNOW,3)
            if n:
                f.box(x,z,w,19,col,2)
            f.text(x+w+10,z+16,str(n),17,col,700)
        if i<2:
            f.line(33,y+99,1080,y+99,RULE,1)
    f.text(33,509,'同一刻度为 0 至 40 车。按点直发时，分别在各点取整，组间不调剂收入。',16,TEXT)
    f.save(out,6,'只计算数量必要条件。没有构造跨线装车方案，没有证明可装或按时。')


def render(out,d):
    out.mkdir(parents=True)
    for method in (admission,carton,custody,contracts,conditions,resources):
        method(out,d)
