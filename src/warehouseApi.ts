import {runResponseError} from './runManagement';
export async function warehouseApi(path:string,body?:unknown,options:Pick<RequestInit,'keepalive'>={}){
 const isRead=body===undefined;
 const request={...options,...(isRead?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})};
 let response:Response,raw:string;
 for(let attempt=0;;attempt++){
  const canRetry=isRead&&attempt===0;
  try{
   response=await fetch('/api/warehouse/'+path,request);
   raw=await response.text();
   const unavailable=[502,503,504].includes(response.status)||(response.ok&&!raw.trim());
   if(!canRetry||!unavailable)break;
  }catch{
   if(!canRetry)throw Error('无法连接仓储服务，请检查独立展示工作台后端后重试。');
  }
  await new Promise(resolve=>setTimeout(resolve,300));
 }
 let payload:any;
 try{payload=JSON.parse(raw)}catch{
  if(!response.ok)throw Error(`仓储服务暂时不可用（HTTP ${response.status}），请检查独立展示工作台后端后重试。`);
  throw Error(raw.trim()?'仓储服务返回无效JSON，请重试。':'仓储服务返回空响应，请重试。');
 }
 if(!response.ok)throw runResponseError(response,payload);
 return payload;
}
