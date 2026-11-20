import * as T from 'three';

type Stage='activeInterval'|'cpu'|'state'|'prepare'|'matrix'|'submit'|'gpu'|'shadow'|'main';
type TimerExtension={TIME_ELAPSED_EXT:number;GPU_DISJOINT_EXT:number};
type FrameSample={visibleVehicles:number;visibleForklifts:number;visibleCargo:number};
function summarize(values:number[]) {
  const v=values.slice().sort((a,b)=>a-b);
  if(!v.length)return null;
  return {n:v.length,mean:v.reduce((a,b)=>a+b,0)/v.length,p95:v[Math.ceil(v.length*.95)-1],p99:v[Math.ceil(v.length*.99)-1],over833:v.filter(ms=>ms>8.33).length,over50:v.filter(ms=>ms>50).length,max:v.at(-1)};
}
/** Opt-in only. Read completed async queries on later frames, without blocking WebGL. */
export function installFrameMetrics(renderer:T.WebGLRenderer,inspect:()=>unknown) {
  if(!new URLSearchParams(location.search).has('motionProfile'))return null;
  const gl=renderer.getContext() as WebGL2RenderingContext;
  const ext=gl.getExtension('EXT_disjoint_timer_query_webgl2') as TimerExtension|null;
  const values:Record<Stage,number[]>={activeInterval:[],cpu:[],state:[],prepare:[],matrix:[],submit:[],gpu:[],main:[],shadow:[]};
  // Each stage keeps at most two minutes at 300 Hz. Profiles can stay open indefinitely.
  const limit=36000, samples:Partial<Record<Stage,number>>={};
  function record(stage:Stage,ms:number){
    const index=samples[stage]??0;
    values[stage][index%limit]=ms;
    samples[stage]=index+1;
  }
  let activeMotion=false,previousMotionFinish=0;
  const pending:{q:WebGLQuery;stage:Stage;epoch:number}[]=[];
  let epoch=0,frames=0,disjoint=0,active:{q:WebGLQuery;stage:Stage;epoch:number}|null=null,split=false;
  let objects:FrameSample={visibleVehicles:0,visibleForklifts:0,visibleCargo:0};
  const maxima={...objects};
  function begin(stage:Stage){if(!ext||active)return;const q=gl.createQuery();if(!q)return;active={q,stage,epoch};gl.beginQuery(ext.TIME_ELAPSED_EXT,q)}
  function end(){if(!ext||!active)return;gl.endQuery(ext.TIME_ELAPSED_EXT);pending.push(active);active=null}
  const shadowMap=renderer.shadowMap,original=shadowMap.render;
  shadowMap.render=function(...args){
    if(!split)return original.apply(this,args);
    begin('shadow');try{return original.apply(this,args)}finally{end();begin('main')}
  };
  function clearPending(){for(const p of pending)gl.deleteQuery(p.q);pending.length=0}
  const api={inspect,
    reset(){epoch++;previousMotionFinish=0;frames=0;disjoint=0;for(const k of Object.keys(values) as Stage[]){values[k].length=0;samples[k]=0}Object.assign(maxima,{visibleVehicles:0,visibleForklifts:0,visibleCargo:0})},
    read(){return {frames,maxSamplesPerStage:limit,disjoint,gpuTimer:!!ext,postprocessing:'none',objects,peakObjects:{...maxima},memory:{...renderer.info.memory},stages:Object.fromEntries(Object.entries(values).map(([k,v])=>[k,summarize(v)]))}},
  };
  const host=window as Window&{__loadagentProbe?:typeof api};host.__loadagentProbe=api;
  return {
    activity(moving:boolean){activeMotion=moving;if(!moving)previousMotionFinish=0},
    beginFrame(){
      frames++;split=false;
      if(!ext)return;
      if(gl.getParameter(ext.GPU_DISJOINT_EXT)){disjoint+=pending.length;clearPending();return}
      while(pending.length&&gl.getQueryParameter(pending[0].q,gl.QUERY_RESULT_AVAILABLE)){
        const p=pending.shift()!;
        if(p.epoch===epoch)record(p.stage,gl.getQueryParameter(p.q,gl.QUERY_RESULT)/1e6);
        gl.deleteQuery(p.q);
      }
      if(pending.length>16)return;
      if(frames%16===0)begin('gpu');
      else if(frames%16===8)split=true;
    },
    finish(start:number,stateEnd:number,matrixStart:number,matrixEnd:number,counts:FrameSample){
      end();split=false;const finish=performance.now();
      if(activeMotion){
        if(previousMotionFinish)record('activeInterval',finish-previousMotionFinish);
        previousMotionFinish=finish;
      }
      record('cpu',finish-start);record('state',stateEnd-start);record('prepare',matrixStart-stateEnd);
      record('matrix',matrixEnd-matrixStart);record('submit',finish-matrixEnd);
      objects=counts;for(const k of Object.keys(counts) as (keyof FrameSample)[])maxima[k]=Math.max(maxima[k],counts[k]);
    },
    dispose(){shadowMap.render=original;end();clearPending();if(host.__loadagentProbe===api)delete host.__loadagentProbe}
  };
}

