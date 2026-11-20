import {useEffect, useState} from 'react';
import './socialFleetCosts.css';

const labels:Record<string,string> = {transport:'运输', vehicle_wait:'车辆等待', forklift:'叉车', labor:'人工', carrier:'载具', material:'包材', packing_labor:'前置包装人工', cancellation:'取消', rescue:'救援'};
const statuses:Record<string,string> = {KNOWN:'已确认', UNKNOWN:'待补', PENDING:'待反馈', PROVISIONAL:'暂估', NOT_APPLICABLE:'未发生', COMMITTED:'已承诺', NOT_COMMITTED:'未接单'};
const money = (value:number|null) => value == null ? '待补' : (value / 100).toLocaleString('zh-CN', {style:'currency', currency:'CNY'});

export default function SocialFleetCosts() {
  const [source, setSource] = useState('');
  const [sample, setSample] = useState('');
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/social-fleet/cost-contract', {signal:controller.signal}).then(async response => {
      const data = await response.json();
      if (!response.ok) throw Error(data.error || '费用契约读取失败');
      const text = JSON.stringify(data.sample, null, 2);
      setSource(text);
      setSample(text);
    }).catch(error => {if (error.name !== 'AbortError') setError(String(error));});
    return () => controller.abort();
  }, []);

  function edit(value:string) {
    setSource(value);
    setResult(null);
    setError('');
  }

  async function calculate() {
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const response = await fetch('/api/social-fleet/cost-preview', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(JSON.parse(source))});
      const data = await response.json();
      if (!response.ok) throw Error(data.error || '费用核算失败');
      setResult(data);
    } catch (error) {setError(String(error));}
    finally {setBusy(false);}
  }

  async function download(format:string) {
    setBusy(true);
    setError('');
    try {
      const response = await fetch('/api/social-fleet/cost-export', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({input:JSON.parse(source), format, result_hash:result.result_hash})});
      if (!response.ok) throw Error((await response.json()).error || '导出失败');
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'social-fleet-cost.' + format;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {setError(String(error));}
    finally {setBusy(false);}
  }

  return <details className="social-fleet-costs">
    <summary>社会运力费用核算</summary>
    <div className="social-fleet-content">
      <p>仿真费率 · 按运输任务核算 · 预计、承诺与实际账本</p>
      <label>任务与作业事件JSON<textarea aria-label="社会运力费用输入" value={source} disabled={busy} onChange={event => edit(event.target.value)}/></label>
      <div className="social-fleet-actions">
        <button disabled={busy || !source} onClick={calculate}>核算费用</button>
        <button disabled={busy || !sample} onClick={() => edit(sample)}>加载三订单样例</button>
        <label>读取输入文件<input type="file" accept=".json,application/json" disabled={busy} onChange={async event => {
          const file = event.target.files?.[0];
          if (file) {try {edit(await file.text());} catch (error) {setError(String(error));}}
          event.target.value = '';
        }}/></label>
      </div>
      {error && <p role="alert" className="archive-alert">{error}</p>}
      {result && <>
        <p role="status">已知成本小计 <strong data-testid="social-cost-subtotal">{money(result.actual_summary.known_subtotal_cents)}</strong>　完整总成本 {money(result.actual_summary.total_cents)}</p>
        {result.actual_summary.incomplete_components.length > 0 && <p>待补项 {[...new Set(result.actual_summary.incomplete_components.map((key:string) => labels[key.split('/').at(-1)!]))].join('、')}</p>}
        {result.postcheck.status === 'FAILED' && <p role="alert">执行后检异常 {result.postcheck.issues.map((issue:any) => issue.code + ' ' + issue.order_id).join('、')}</p>}
        {result.postcheck.status === 'PENDING' && <p>待发运订单 {result.postcheck.pending_orders.join('、')}</p>}
        {result.tasks.map((task:any) => <section key={task.task_id}>
          <h3>{task.task_id} · {task.vehicle_type} · {task.order_ids.length}个订单</h3>
          <p>发车截止 {task.deadline}　候选目标 {money(task.estimated.objective_cents)}　保守校验 {task.estimated.feasible ? '通过' : '不可行'}</p>
          <table><thead><tr><th>阶段</th><th>费用项</th><th>金额</th><th>状态</th></tr></thead><tbody>
            {(['estimated', 'committed', 'actual'] as const).flatMap(stage => {
              const entries = stage === 'committed' ? [{component_id:'transport', amount_cents:task.committed.quote_cents, status:task.committed.status}] : task[stage].items;
              return entries.map((entry:any) => <tr key={stage + entry.component_id}><td>{{estimated:'预计', committed:'承诺', actual:'实际'}[stage]}</td><td>{labels[entry.component_id]}</td><td>{money(entry.amount_cents)}</td><td>{stage === 'estimated' && entry.status === 'KNOWN' ? '已估算' : statuses[entry.status]}</td></tr>);
            })}
          </tbody></table>
          <p>{task.estimated.label}</p>
        </section>)}
        <div className="social-fleet-actions">{['json','csv','xlsx','html'].map(format => <button key={format} disabled={busy} onClick={() => download(format)}>导出 {format.toUpperCase()}</button>)}</div>
        <details><summary>输入与费用版本</summary><pre>{JSON.stringify(result.identity, null, 2)}</pre></details>
      </>}
    </div>
  </details>;
}
