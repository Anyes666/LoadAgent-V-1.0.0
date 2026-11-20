import {defineConfig} from 'vite';
import {fileURLToPath} from 'node:url';
const workspaceRoot=fileURLToPath(new URL('.',import.meta.url));
export default defineConfig({plugins:[{
 name:'showcase-service-identity',
 configureServer(server){
  server.middlewares.use('/__showcase_identity',(_request,response)=>{
   response.setHeader('Content-Type','application/json; charset=utf-8');
   response.end(JSON.stringify({app:'showcase-ui01-frontend',workspace_root:workspaceRoot}));
  });
 },
}],optimizeDeps:{entries:['index.html']},server:{host:'127.0.0.1',port:8611,strictPort:true,watch:{ignored:['**/artifacts/**','**/acceptance/**','**/runtime/**','**/exports/**','**/v2-native/**','**/engines/**','**/.Codex/**']},fs:{deny:['.env','.env.*','*.{crt,pem,key,p12,pfx,cer,der}','.npmrc','.yarnrc.yml','**/.git/**','**/.Codex/**','**/artifacts/**','**/engines/**','**/deliverables/**','**/*.{sqlite,sqlite3,db,xlsx,xls,csv,zip}','**/runtime/**','**/acceptance/**','**/reference/**','**/exports/**']},proxy:{'/api':'http://127.0.0.1:8612'}}});
