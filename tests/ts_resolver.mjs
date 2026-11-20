// 仅用于 Node 契约测试：把源码里 Vite 风格的无扩展名相对导入补成 .ts。
// 不改变任何生产构建配置；浏览器与 tsc 仍按 moduleResolution=Bundler 工作。
export async function resolve(specifier,context,nextResolve){
 if((specifier.startsWith('./')||specifier.startsWith('../'))&&!/\.[a-z0-9]+$/i.test(specifier)){
  try{return await nextResolve(specifier+'.ts',context)}catch{}
 }
 return nextResolve(specifier,context);
}
