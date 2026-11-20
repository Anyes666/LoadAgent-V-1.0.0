import React,{useState} from 'react';
import {dispatchApi,PreflightIssues} from './DispatchWizard';

type Result={strategy_id:string;available:boolean;issues:{code:string;message:string}[];config_source:string;reference_economics_confirmation_required:boolean};
type Props={datasetId?:string;upload:{filename:string;base64:string}|null;onChoose:(strategy:string)=>void};

export default function StrategyCompatibility({datasetId,upload,onChoose}:Props){
 const [results,setResults]=useState<Result[]|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 async function check(){
  setBusy(true);setError('');setResults(null);
  try{
   const data=await dispatchApi('dispatch/compatibility',datasetId?{dataset_id:datasetId}:upload);
   setResults(data.strategies);
  }catch(error){setError(error instanceof Error?error.message:String(error))}
  finally{setBusy(false)}
 }
 return <section className="strategy-compatibility" aria-label="策略兼容检查">
  <div className="compatibility-heading"><h2>策略兼容检查</h2><button disabled={busy||(!datasetId&&!upload)} onClick={check}>{busy?'正在检查…':'检查三种策略'}</button></div>
  {error&&<p role="alert">{error}</p>}
  {busy&&<p role="status">正在检查输入、配置与原生契约。</p>}
  {results&&<div className="compatibility-results">{results.map(result=><article key={result.strategy_id}>
   <h3>{result.strategy_id}</h3><p className={'badge '+(result.available?'success':'warning')}>{result.available?'输入兼容，进入运行配置':`${result.issues.length.toLocaleString()} 项待处理`}</p>
   <p>{result.config_source}</p>
   {result.reference_economics_confirmation_required&&<p>本次按确认参考计费后的输入条件检查，正式运行需在向导确认。</p>}
   {result.issues.length>0&&<details><summary>查看原因</summary><PreflightIssues issues={result.issues.slice(0,50)}/>{result.issues.length>50&&<p>显示前 50 项，完整明细可在运行向导查看。</p>}</details>}
   <a href={`/api/template?strategy=${result.strategy_id}`} download>下载运行模板</a>
   {datasetId&&<button onClick={()=>onChoose(result.strategy_id)}>配置 {result.strategy_id} 运行</button>}
  </article>)}</div>}
 </section>;
}
