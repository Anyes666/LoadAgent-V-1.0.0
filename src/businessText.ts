/** Presentation vocabulary only; persisted answers and tool identities stay intact. */
const vocabulary:Record<string,string>={
 query_placements:'装载明细查询',query_events:'作业事件查询',query_cargo:'货物信息查询',query_order:'订单信息查询',query_vehicle:'车辆分配查询',query_risks:'风险记录查询',get_risk_detail:'风险详情查询',query_data_quality:'数据质量查询',get_current_run:'当前运行查询',get_run_summary:'运行概况查询',get_dispatch_result:'调度结果查询',explain_dispatch_result:'调度依据整理',get_business_rules:'业务规则查询',
 planned_units:'计划装载件数',physical_units:'货物总件数',required_errors:'数据校验问题',load_seq:'装载顺序',record_id:'货物编号',physical_id:'逐件货物编号',evidence_id:'证据编号',not_found:'未找到记录',computed:'已保存算法结果',synthetic:'模拟生成尺寸',UNKNOWN:'待确认',null:'未提供',Placement:'装载位置',placement:'装载位置'
};
const tokens=new RegExp('\\b('+Object.keys(vocabulary).join('|')+')\\b','g');
export function businessText(text:string){return text.replace(/\bexact_load_sequences(?:\.([A-Za-z0-9-]+))?\b/g,(_,id)=>'逐件装载顺序记录'+(id?'（'+id+'）':'')).replace(tokens,token=>vocabulary[token]);}
export function evidenceLabel(text:string){const parts=text.split(' · ');if(parts[0]==='规划装载')parts[0]='关联规划装载事件';if(parts[0]==='规划放置完成')parts[0]='关联货物放置事件';return businessText(parts.join(' · '));}
