import {readFile} from 'node:fs/promises';
import {stripTypeScriptTypes} from 'node:module';
const modules=new Map();
export async function loadTS(url){
 const key=url.href;if(modules.has(key))return modules.get(key);
 let source=stripTypeScriptTypes(await readFile(url,'utf8'));
 for(const match of [...source.matchAll(/from\s+(['"])([^'"]+)\1/g)]){
  const target=match[2];const resolved=target.startsWith('.')?await loadTS(new URL(target+'.ts',url)):import.meta.resolve(target);
  source=source.replace(match[0],'from '+JSON.stringify(resolved));
 }
 const result='data:text/javascript;base64,'+Buffer.from(source).toString('base64');modules.set(key,result);return result;
}
