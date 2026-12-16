// Private reporting only. Requires the local @oai/artifact-tool package. No network calls.
import fs from "node:fs/promises";
import path from "node:path";
import {createHash} from "node:crypto";
import {pathToFileURL} from "node:url";
import {createRequire} from "node:module";
const pkg = process.env.SHEET_LIB
  ? await import(pathToFileURL(createRequire(path.join(process.env.SHEET_LIB,"loader.cjs")).resolve("@oai/artifact-tool")).href)
  : await import("@oai/artifact-tool");
const {Workbook,SpreadsheetFile} = pkg;
const id=process.argv[2], trial=process.argv[3];
if (!/^RUN_\d{8}_\d{6}_fit(_\d+)?$/.test(id) || !/^v\d+$/.test(trial)) throw Error("batch/trial");
const root=process.cwd(), base=path.join(root,"artifacts/linyi_cargo_fit",id);
const getJSON=async file=>JSON.parse(await fs.readFile(file,"utf8"));
const manifest=await getJSON(path.join(base,"manifest.json"));
const dir=path.resolve(root,"..",manifest.private_output);
const vault=path.resolve(root,"../企业数据/LoadAgent_临沂货物适配_DEV");
if(path.dirname(dir)!==vault||path.basename(dir)!==id||manifest.status!=="SUCCESS")throw Error("unverified location");
const out=path.join(vault,"复核工作簿_"+id.slice(4,19),trial);
await fs.mkdir(path.dirname(out),{recursive:true});
await fs.mkdir(out);
const log=(s)=>console.log(s);
const check=(ok,label)=>{if(!ok)throw Error(label);};
async function readRows(file){
  const buf=await fs.readFile(path.join(dir,file));
  check(createHash("sha256").update(buf).digest("hex")===manifest.private_hashes[file],"private hash");
  return buf.toString("utf8").trim().split("\n").map(s=>JSON.parse(s));
}
const rows=await readRows("tickets.jsonl"), units=await readRows("pallets.jsonl");
const byId=new Map(rows.map(r=>[r.ticket,r]));
const sample=rows.filter(r=>r.priority).sort((a,b)=>a.priority.localeCompare(b.priority)||a.ticket.localeCompare(b.ticket));
const book=Workbook.create();
const labels=await getJSON(path.join(base,"codebook.json"));

const front=book.worksheets.add("研究概览");
const per=book.worksheets.add("运单核查");
const labor=book.worksheets.add("工序工时");
const pallets=book.worksheets.add("子托明细");
const history=book.worksheets.add("同名参照");
const cases=book.worksheets.add("重点案例");
const clocks=book.worksheets.add("估计时刻");
const perturb=book.worksheets.add("尺寸扰动");
const keys=book.worksheets.add("规则说明");
const ink="#153453", teal="#006C69", steel="#405A71", grey="#F2F2F2", light="#DAEEEA";
const font=(color=ink,bold=false,size=10)=>({name:"Helvetica Neue",size,color,bold});
const line=(color)=>({style:"thin",color});
const fmt={int:"#,##0;[Red](#,##0);0",mass:"#,##0.000;[Red](#,##0.000);0.000",pct:"0.00%;[Red](0.00%);0.00%",
  vol:"#,##0.0000;[Red](#,##0.0000);0.0000",decimal:"#,##0.00;[Red](#,##0.00);0.00"};
const col=i=>(i>26 ? col(Math.floor((i-1)/26)):"")+String.fromCharCode(65+(i-1)%26);
const put=(w,a,v)=>{w.getRange(a).values=[[v]];};
const formula=(w,a,v)=>{w.getRange(a).formulas=[[v]];};
const yes=ok=>ok?"是":"否";
const band=(w,a,fill=grey)=>{const q=w.getRange(a);q.format.fill=fill;q.format.font=font(ink,true);q.format.horizontalAlignment="center";q.format.rowHeight=14;};
function start(w,title,note,widths,end){
  const last=col(1+widths.length);
  w.showGridLines=false;
  const area=w.getRange("A1:"+last+end);
  area.format.font=font();area.format.rowHeight=14;area.format.verticalAlignment="center";
  w.getRange("A:A").format.columnWidth=2.83203125;
  widths.forEach((width,j)=>{w.getRange(col(j+2)+":"+col(j+2)).format.columnWidth=width;});
  put(w,"B2",title);const h=w.getRange("B2:"+last+"2");
  h.format.font=font(ink,true,14);h.format.rowHeight=25;h.format.borders={bottom:line("#146C73")};
  put(w,"B3",w.name);w.getRange("B3").format.font=font(teal,true);w.getRange("B3").format.rowHeight=17;
  put(w,"B5",note);w.getRange("B5").format.font=font(steel);w.getRange("B5").format.rowHeight=18;
  w.freezePanes.freezeRows(6);
  return last;
}
function data(w,title,note,heads,widths,body,tname,numeric){
  check(heads.length===widths.length && body.every(r=>r.length===heads.length),tname+" dimension");
  const end=body.length+6,last=start(w,title,note,widths,end);
  w.getRange("B6:"+last+"6").values=[heads];
  for(let i=0;i<body.length;i+=500){
    const block=body.slice(i,i+500);
    w.getRange("B"+(i+7)+":"+last+(i+6+block.length)).values=block;
  }
  const table=w.tables.add("B6:"+last+end,true,tname);
  table.style="TableStyleLight1";table.showFilterButton=true;table.showBandedRows=false;
  band(w,"B6:"+last+"6");
  for(const [letter,kind] of Object.entries(numeric)){
    const q=w.getRange(letter+"7:"+letter+end);
    q.setNumberFormat(fmt[kind]);q.format.horizontalAlignment="right";
  }
  w.getRange("B7:B"+end).format.font=font(teal,true);
  w.freezePanes.freezeColumns(2);
  log(tname+" "+body.length);
}

const joins=a=>a.length?a.join("、"):"";
const trReason=v=>({"外形敏感-raw_vehicle":"车型集合变化","外形敏感-nominal":"名义判断变化","外形敏感-strict":"坐标判断变化",
 "外形敏感-built":"可构造性变化","外形敏感-count":"假想托数变化",FILM_LOW:"低位行程边缘",FILM_HIGH:"高位行程边缘",
 "候选及界面全核":"名义通过全列"}[v]||labels.review[v.replace("品类-","")]||v);
const delta=r=>[r.check.center_x_mm,r.check.center_y_mm];
const basis={unresolved:"无外形依据",generic_list:"通用货名清单",name_form:"外形词匹配"};
const historyName={IN_RANGE_BOTH:"两项在区间内",OUTSIDE_EITHER:"至少一项在区间外",NO_REFERENCE:"无有效同名",LOW_SUPPORT:"同名不足20票",INVALID_CURRENT:"本票量值缺失"};
const positionName={BELOW:"低于下界",IN_RANGE:"区间内",ABOVE:"高于上界"};
const archName={GENERATED_SYNTHETIC:"历史合成",GENERATED_REVIEW_REQUIRED:"历史合成待核",UNRESOLVED_NAME:"历史外形未知"};
const note=r=>{
 if(r.route==="CONDITIONAL")return "两项坐标相容，限静态研究";
 if(r.route==="PRECISION")return "缺口来自坐标口径，不能判定物理失效";
 if(r.route==="REVIEW"||r.route==="SCOPE")return "保存货名风险线索，不据此识别货物实质";
 if(r.route==="PACKAGING")return "商品名称与外包装无法区分";
 if(r.route==="FORM")return "只保留载具线索，不分派专用设备";
 if(r.route==="UNRESOLVED")return "只参与三种等效外形的敏感性分析";
 return "静态筛查未通过，原票仍计入分母";
};
const asMat=rows.map(r=>{
 const t=r.check;
 return [r.ticket,r.lane,r.stop,r.pieces,r.weight_g/1000,r.declared_mm3/1e9,
 labels.routes[r.route],r.priority||null,basis[r.basis],r.family,labels.hints[r.hint],
 joins(r.flags.map(x=>labels.review[x])),yes(r.historic_screen),yes(r.narrow),yes(r.narrow&&t.nominal_pack),
 yes(r.route==="PRECISION"),yes(!!r.work_pack),yes(!!r.work_ready),r.scan_estimate.slice(11,19),
 ...t.mm,t.max_piece_g/1000,t.gross_height_mm,...r.profile_units,t.label_error_mm,t.min_margin_mm,
 t.seat_mm2===null?null:t.seat_mm2/1e6,t.gross_mm3===null?null:t.gross_mm3/1e9,yes(r.changes.nominal),
 yes(r.within_reference_hours),t.unbuilt_pieces,...delta(r),joins(t.issues.map(x=>labels.headers[x])),note(r)];
});
data(per,"按票核查货物与设备条件","B 至 G 列为研究索引和原表数量。T 列为估计时刻，U 列起为几何推演。空白表示无计算结果，所有票均未获执行许可。",
 ["研究票码","线路","研究点","原件数","原重 kg","原方 m³","核查分类","案例组","外形依据","货类线索","形态提示","复核提示","旧版入选","普通核查池","名义通过","坐标待核","静态候选","预组托假设","估计时刻",
 "等效长 mm","等效宽 mm","等效高 mm","估最大件 kg","推演托高 mm","基准托数","长形托数","板形托数","贴标差 mm","支承余量 mm","托底合计 m²","托外廓 m³","外形敏感","班次时段内","未构造件数","抓放差 X mm","抓放差 Y mm","静态问题可重叠","证据边界"],
 [15,11,15,12,14,14,23,11,18,28,20,38,14,15,14,14,14,14,15,15,15,15,16,16,14,14,14,15,18,17,16,15,15,15,18,18,116,112],
 asMat,"Tickets",{E:"int",F:"mass",G:"vol",U:"int",V:"int",W:"int",X:"mass",Y:"int",Z:"int",AA:"int",AB:"int",AC:"decimal",AD:"decimal",AE:"decimal",AF:"vol",AI:"int",AJ:"decimal",AK:"decimal"});

const effort=rows.filter(r=>r.work_pack||r.work_ready).map(r=>{
  const a=r.work_pack,b=r.work_ready,f=a?.fixed_s;
  return [r.ticket,labels.routes[r.route],r.pieces,r.check.unit_count,r.check.seat_mm2/1e6,
    ...["DWS","ISSUE","ASSEMBLE","RECYCLE","FILM","RELEASE"].map(k=>f?.[k]??null),
    a?.fixed_total_s??null,a?.ref_min_s??null,a?.ref_max_s??null,b?.fixed_total_s??null,
    b?.ref_min_s??null,b?.ref_max_s??null];
});
data(labor,"单票工序工作量","仅普通核查池内有条件路径，单位为秒。区间参考合成托的移动作业，不含等待、补托、回位、共享车次及运输。空白表示该路径未计。",
 ["研究票码","核查状态","件数","托数","托底合计 m²","量检","分托","逐件码托","料盘回空","包装贴标","输出","仓组固定","仓组参照低","仓组参照高","预组固定","预组参照低","预组参照高"],
 [15,23,11,11,16,12,12,13,14,14,12,15,15,15,15,15,15],effort,"Services",
 {D:"int",E:"int",F:"decimal",G:"int",H:"int",I:"int",J:"int",K:"int",L:"int",M:"int",N:"int",O:"int",P:"int",Q:"int",R:"int"});
data(pallets,"基准外形下的假想子托","每行仅代表固定朝向、单层、不混票的几何推演。整票同车。托数不代表实际需求，未构造件数保留在运单核查。",
 ["研究票码","票内托序","模拟首件序","模拟末件序","托内件数","分摊重 kg","模拟毛重 kg","分摊方 m³","推演托高 mm","外廓方 m³","偏心 X mm","偏心 Y mm","最小余量 mm","票级去向","贴标差 mm"],
 [15,13,16,16,13,15,17,16,17,16,16,16,18,24,16],
 units.map(u=>{const t=byId.get(u.ticket);
   return [u.ticket,u.unit,u.first,u.last,u.pieces,u.net_g/1000,u.gross_g/1000,u.declared_mm3/1e9,
     u.gross_height_mm,u.outer_mm3/1e9,u.cx_mm,u.cy_mm,u.min_margin_mm,labels.routes[t.route],t.check.label_error_mm];
 }),"Pallets",{C:"int",D:"int",E:"int",F:"int",G:"mass",H:"mass",I:"vol",J:"int",K:"vol",L:"decimal",M:"decimal",N:"decimal",P:"decimal"});
data(history,"2025 年 7 月同名申报对照","以每票的单件均值比较。只有历史同名有效样本达到 20 票时才展示第 5 和第 95 百分位。区间外不等于填错。",
 ["研究票码","对照判断","历史同名票","有效同名票","本票件均 kg","重 P05 kg","重 P95 kg","件均重位置","本票件均 m³","方 P05 m³","方 P95 m³","件均方位置","旧几何来源","原票回查","设备筛查"],
 [16,25,16,16,17,16,16,17,18,16,16,17,23,18,23],
 rows.map(r=>{
  const h=r.history;
  return [r.ticket,historyName[h.status],h.same_name_waybills,h.usable_reference_waybills,r.weight_g/1000/r.pieces,
    ...(h.weight_kg_per_piece_p05_p95||[null,null]),positionName[h.weight_position]||null,
    r.declared_mm3/1e9/r.pieces,...(h.volume_m3_per_piece_p05_p95||[null,null]),positionName[h.volume_position]||null,
    archName[r.archive.archived_geometry],r.archive.archived_identity?"原行一致":"未核",labels.routes[r.route]];
 }),"ReferenceCases",{D:"int",E:"int",F:"mass",G:"mass",H:"mass",J:"vol",K:"vol",L:"vol"});
data(cases,"重点案例的档案核查","A 收录全部名义通过票，B 补充各线路及不同问题案例。只用于解释和追溯，不把样本比例推至全部运单。",
 ["研究票码","案例组","线路","核查分类","名称参照","基准托数","证据来源","抓放差 X mm","抓放差 Y mm","贴标差 mm","入选原因","结论边界"],
 [16,12,12,23,24,15,24,18,18,17,79,59],
 sample.map(r=>[r.ticket,r.priority,r.lane,labels.routes[r.route],historyName[r.history.status],r.check.unit_count,
 archName[r.archive.archived_geometry],...delta(r),r.check.label_error_mm,joins(r.verify_reasons.map(trReason)),note(r)]),
 "ReviewCases",{G:"int",I:"decimal",J:"decimal",K:"decimal"});
data(clocks,"同票入库时刻的三次推演","仅开单时间来自原始记录。估计值 101、202、303 共用相同 1,399 票，班内指 08:00 至 16:00 前。不能核定实际超时。",
 ["研究票码","开单时刻","估计 101","估计 202","估计 303","班内 101","班内 202","班内 303","归班变化","两项坐标通过","推演托数","研究点"],
 [16,16,16,16,16,14,14,14,15,19,14,15],
 rows.map(r=>[r.ticket,r.opened.slice(11,19),...r.estimated_times.map(t=>t.slice(11,19)),
   ...r.estimated_in_shift.map(yes),yes(new Set(r.estimated_in_shift).size>1),yes(!!r.work_pack),r.check.unit_count,r.stop]),"Clocks",{L:"int"});

const gridRows = await readRows("shape_grid.jsonl");
const variants=new Map();
for(const row of gridRows){
 if(!variants.has(row.ticket))variants.set(row.ticket,[]);
 variants.get(row.ticket).push(row);
}
const gridKeys=[90,100,110].flatMap(d=>[90,100,110].map(w=>d+"/"+w));
const pairs=rows.filter(r=>r.narrow).map(r=>{
 const gs=variants.get(r.ticket);
 check(gs.length===9&&gs.every((c,i)=>c.depth_pct+"/"+c.width_pct===gridKeys[i]),"grid coverage");
 const n=gs.filter(c=>c.nominal).length;
 const verdict=n===9?"九格均通过":n===0?"九格均未过":"判定有变化";
 return [r.ticket,verdict,n,yes(r.check.nominal_pack),yes(!!r.work_pack),
   ...gs.map(c=>yes(c.nominal)),historyName[r.history.status]];
});
data(perturb,"同一票在九种尺寸比例下的名义结果","表头的两个百分数依次为长高比、宽高比相对模板的比例。原件数和申报体积保持不变。九格均不计两项坐标限制。",
 ["研究票码","稳定性","通过格数","基准通过","基准双坐标",...gridKeys.map(x=>x.replace("/","% / ")+"%"),"历史同名参照"],
 [16,19,14,15,17,...Array(9).fill(18),24],pairs,"ShapeChecks",{D:"int"});
perturb.getRange("K7:K"+(pairs.length+6)).format.fill=light;
const guides=[
 ["研究边界","同日开发样本","F11 已匹配运单。12 条候选专线覆盖 24 个研究点。不可外推总体业务或真实班次表现。"],
 ["研究边界","计量假设","原表重量按同类列解释为千克，体积按立方米。计费方、实测方、包装皮重是否计入均待核。"],
 ["研究边界","关联方法","本批次 ID 与研究票码联合查找受控行号索引。不要把本批票码单独当成其他批次的键。"],
 ["运单核查","原件数","登记件数。静态推演暂按一件对应一个等效搬运件，实物包装可能一对多或多对一。"],
 ["运单核查","普通核查池","通用货名且无取整或品类、包装歧义提示。货名和外形匹配不能证明使用普通干货纸箱。"],
 ["运单核查","名义通过","核查池内可以组托，单件质量、接触面、缠膜、静态支承、七位暂存及车型必要条件通过。"],
 ["运单核查","坐标待核","名义通过，抓放中心或贴标面有取整偏差。半毫米差来自模型约定，不能据此判定实体设备故障。"],
 ["运单核查","静态候选","通过两项坐标核对。未对企业票运行完整车间事件或碰撞验证，缺实物、包装、抓取与运输固定证据。"],
 ["运单核查","预组托假设","同一模拟规格的预组托旁路，假设已经组好合格整托。不能推断原票已有托盘。"],
 ["运单核查","估计时刻","用历史扩展时钟种子 101 估计入库时刻。班次按 08:00 至 16:00 前对照，不用于认定超时或计罚。"],
 ["运单核查","几何与质量","等效长、宽、高按分摊票方和模板比例生成。估最大件重按整克均分并将余数依次归前件。"],
 ["运单核查","基准与备选","长形、板形仅扰动外形未明票。托数为空表示无法构造。外形敏感指三情景中名义通过与否发生变化。"],
 ["运单核查","偏差和支承","贴标与抓放差量按 Java 坐标减去校验器坐标。支承余量按水平静止、均质箱和居中托材估计。"],
 ["子托明细","模拟件序","每票从一开始编号，按固定顺序铺一层。不得混票、旋转、堆叠或分开车辆。"],
 ["子托明细","模拟毛重","模型每托另计 25 kg 托盘和 2 kg 包材。核实原重是否已含皮重，严防重复计入。"],
 ["子托明细","体积","分摊方按登记件数在票内分摊。托外廓按整托底面乘总高计，包含空隙，不等同于计费体积。"],
 ["工序工时","仓内组托","每托 n 件的固定工序为 167 + 17n 秒。固定工序合计与移动参照均为模型工作量，不是实际完成时长。"],
 ["工序工时","同规格预组托","只计量检和输出的固定工序 34 + 2n 秒。上游包装投入未计，比较时只选两条路径均有值的同一批票。"],
 ["工序工时","移动参照","并线、输送、分流、潜伏车、龙门入位、空叉定位、出托、叉装。低高值取各路径合成托这八段合计的极值。"],
 ["同名参照","同名组","去除空白后精确匹配。仅按历史同名运单件均值核对分布，不根据同名填充实物规格或改变票值。"],
 ["同名参照","区间边界","至少 20 票有效参考，按原票等权在第 5、第 95 百分位线性插值。两端含边界，展示值有取整。"],
 ["同名参照","旧几何来源","旧训练集为同一来源行的历史派生物。历史合成、历史合成待核及外形未知均非实测。"],
 ["重点案例","入选与可比性","A 为全部名义通过票，B 为线路、去向、疑点与敏感性补充。目的选取不具备总体代表性。"],
 ["尺寸扰动","固定范围","普通核查池的九格名义结果只测试工程假设，不能解释为九次观测或实际概率。"],
 ["估计时刻","三种估计","上午 8 时至下午 4 时前只用于教学班次对照。三列不得相加，也不能替代真实的入库扫描。"],
 ["信息保护","证据引用","仅在受控区留存去标识凭证代号。证据冲突不覆盖原表，不把空值当零或默认为可装运。"]
];
data(keys,"数据口径与证据边界","表内的判断均属于离线研究。验证未完成前，不作调度或放行依据。",
 ["适用位置","字段或事项","释义与处理"],[18,27,118],guides,"Glossary",{});
const mainRows=[
 ["全部开发样本",null,"同一开单日，限原表匹配子集"],
 ["旧版演示筛选","N","限定八个目的点和一票一托"],
 ["普通核查池","O","保留通用货名且无其他复核提示的票"],
 ["名义条件通过","P","含整票暂存，限模型条件"],
 ["设备坐标待核","Q","抓放中心或贴标面存在模型偏差"],
 ["两项坐标通过","R","可先做后续隔离验证，实际适配率未知"],
 ["假定同规格预组托","S","旁路情景，不能计为新增实物覆盖"]
];
start(front,"临沂零担仓配  /  企业货物与自动化仓适配","开单日 2026-04-01     ·     "+id+"     ·     LY-CARGO-FIT-1.2     ·     仅限受控核验",[29,13,15,14,18,17,50],29);
function header(row,values){
 front.getRange("B"+row+":H"+row).values=[values];band(front,"B"+row+":H"+row);
 put(front,"A"+row,"x");front.getRange("A"+row).format.font=font("#CAD9DE");
}
header(6,["筛选范围","票数","占全部票","原件数","重量 kg","体积 m³","判读"]);
const end=6+rows.length;
const src=letter=>"'运单核查'!$"+letter+"$7:$"+letter+"$"+end;
for (const [idx,[name,letter,note]] of mainRows.entries()){
 const j=idx+7;
 put(front,"B"+j,name);put(front,"H"+j,"  "+note);
 formula(front,"C"+j,letter?'=COUNTIF('+src(letter)+',"是")':"=COUNTA("+src("B")+")");
 formula(front,"D"+j,'=IFERROR(C'+j+'/$C$7,"n.a.")');
 for(const f of ["E","F","G"])formula(front,f+j,letter?'=SUMIF('+src(letter)+',"是",'+src(f)+')':'=SUM('+src(f)+')');
}
front.getRange("B7:H13").format.rowHeight=14;
for(const [s,kind] of Object.entries({"C7:C13":"int","D7:D13":"pct","E7:E13":"int","F7:F13":"mass","G7:G13":"decimal"}))
 front.getRange(s).setNumberFormat(fmt[kind]);
for(const n of [10,12]){
 const a=front.getRange("B"+n+":H"+n);
 a.format.fill=n===10?"#F0F5F9":light;a.format.font=font(n===10?ink:teal,true);
}
header(15,["历史同名参照","有足够参照","可比占比","区间内","区间外","参照不足","参照口径"]);
const historySource="'同名参照'!$C$7:$C$"+end;
put(front,"B16","2025 年 7 月对照");
formula(front,"E16",'=COUNTIF('+historySource+',"两项在区间内")');
formula(front,"F16",'=COUNTIF('+historySource+',"至少一项在区间外")');
formula(front,"C16","=SUM(E16:F16)");
formula(front,"D16",'=IFERROR(C16/$C$7,"n.a.")');
formula(front,"G16","=$C$7-C16");
put(front,"H16","  历史同名有效票不足 20 票不划分区间");
front.getRange("B16:H16").format.rowHeight=14;
front.getRange("C16:G16").setNumberFormat(fmt.int);
front.getRange("D16").setNumberFormat(fmt.pct);
put(front,"B19","使用顺序");front.getRange("B19:H19").format.fill=grey;front.getRange("B19").format.font=font(ink,true);
[
 ["01    查原始范围","在「运单核查」按票码或专线筛选，在「尺寸扰动」查看普通核查池的九格结果。"],
 ["02    查作业负担","「工序工时」只给有依据的路径计时。「子托明细」按模拟件序列出托内分配。"],
 ["03    对照企业档案","「同名参照」给出历史区间。「重点案例」解释入样原因。「估计时刻」并列三套时钟。"],
 ["04    控制解释","重量、体积单位及包装含义待核，模拟托和时间仅供情景对照。详见「规则说明」。"],
 ["05    保护原始记录","本表只保存研究票码。仅在受控目录中回查原表，任何记录均不得直接用于装车放行。"]
].forEach(([a,b],j)=>{put(front,"B"+(j+20),a);put(front,"C"+(j+20),b);});
front.getRange("B20:B24").format.font=font(teal,true);front.getRange("B20:H24").format.rowHeight=14;
put(front,"B26","输入指纹");put(front,"C26","F11  ·  SHA-256    "+manifest.data_hash.F11);
front.getRange("B26:H26").format.font=font(steel);
put(front,"B27","零值与空白");put(front,"C27","零表示计数为零，空白表示无可用证据或场景未构造。研究仅使用现有档案，不需要现场填报。");
front.getRange("B27:H27").format.font=font(steel);
book.recalculate();
log("recalculated");
const inspect=await book.inspect({kind:"table",range:"研究概览!B6:H17",include:"values,formulas",tableMaxRows:12,tableMaxCols:7});
await fs.writeFile(path.join(out,"table-inspect.txt"),inspect.ndjson||"","utf8");
const errors=await book.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!",options:{useRegex:true,maxResults:20}});
await fs.writeFile(path.join(out,"error-inspect.txt"),errors.ndjson||"","utf8");
log("inspected");
await (await SpreadsheetFile.exportXlsx(book)).save(path.join(out,"临沂货物适配_企业档案逐票核查.xlsx"));
log("exported");
for (const [w,rg] of [[front,"A1:H28"],[per,"A1:L12"],[labor,"A1:R11"],[pallets,"A1:P11"],[history,"A1:P11"],[cases,"A1:K11"],[clocks,"A1:M11"],[perturb,"A1:P12"],[keys,"A1:D32"]]){
 const rendered=await book.render({sheetName:w.name,range:rg,scale:1,format:"png"});
 await fs.writeFile(path.join(out,w.name+".png"),new Uint8Array(await rendered.arrayBuffer()));
 log("preview "+w.name);
}
