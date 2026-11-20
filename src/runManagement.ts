export class RunResponseError extends Error {
 constructor(message:string,readonly code?:string){super(message)}
}
export function datasetUnavailable(code?:string){return code==='DATASET_TRASHED'||code==='DATASET_NOT_FOUND'}
export function runResponseError(response:Response,payload:any,{notifyDataset=true}={}){
 if(notifyDataset&&datasetUnavailable(payload?.code))window.dispatchEvent(new CustomEvent('dataset-unavailable',{detail:{datasetIds:payload.dataset_ids||[],message:payload.error}}));
 if(response.status===409&&payload?.code==='RUN_TRASHED')window.dispatchEvent(new CustomEvent('run-trashed',{detail:{runIds:payload.run_ids||[]}}));
 return new RunResponseError(payload?.error||`请求失败（HTTP ${response.status}）`,payload?.code);
}
export async function manageRuns(path:string,body:unknown,method='POST'){
 const response=await fetch('/api/runs/'+path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const raw=await response.text();let payload:any;
 try{payload=JSON.parse(raw)}catch{throw Error(`运行管理服务暂时不可用（HTTP ${response.status}），请重试。`)}
 if(!response.ok)throw runResponseError(response,payload);
 window.dispatchEvent(new CustomEvent('run-management-changed',{detail:{runIds:payload.run_ids||[payload.run_id],action:path==='trash'?'trash':path==='restore'?'restore':'metadata'}}));
 return payload;
}
