import React from 'react';
import type {DemoConfiguration,DemoMeasurements} from './assets3d/demoWorld';
import {DEFAULT_DEMO} from './assets3d/demoWorld';
import type {Action} from './assets3d/contract';
import './assetDemo.css';
export default function AssetDemoControls({value,onChange,stats}:{value:DemoConfiguration;onChange:(v:DemoConfiguration)=>void;stats:DemoMeasurements|null}){
 const set=(patch:Partial<DemoConfiguration>)=>onChange({...value,...patch});
 const action=(name:Action)=>{
  const patch:Partial<DemoConfiguration>={action:name};
  if(name==='Idle')Object.assign(patch,{lift:0,extension:0,tilt:0,steering:0,drive:0});
  if(name==='ForkInsert')Object.assign(patch,{extension:.6,lift:0});
  if(['Lift','Carry'].includes(name))Object.assign(patch,{extension:.6,lift:.5265});
  if(['Lower','Release'].includes(name))Object.assign(patch,{extension:.6,lift:.0265,tilt:0});
  if(name==='Drive')patch.drive=value.drive===0?2:0;
  if(name==='Steering')patch.steering=.4;
  if(name==='Tilt')patch.tilt=-.10;
  set(patch);
 };
 return <aside className="asset-demo-controls" aria-label="核心设备测试控件"><header><h2>核心设备机构测试</h2><span>DEMO · 独立测试数据</span></header><p>选择设备查看；机构参数只作用于本地模型。</p>
 <label>选择设备<select aria-label="DEMO选择设备" value={value.selected} onChange={e=>set({selected:e.target.value})}>{[['DEMO-FL-01','平衡重叉车'],['DEMO-TRUCK-01','参数化货车'],['DEMO-PALLET-01','托盘'],['DEMO-HU-0001','测试纸箱'],['DEMO-DOCK-01','液压装卸平台'],['DEMO-RACK-01','参数化层板货架']].map(([id,label])=><option key={id} value={id}>{label} · {id}</option>)}{value.selected.startsWith('DEMO-HU-')&&value.selected!=='DEMO-HU-0001'&&<option value={value.selected}>已选测试纸箱 · {value.selected}</option>}</select></label>
 <small data-testid="demo-selected">{value.selected.startsWith('DEMO-')?value.selected:'测试对象'}</small>
 <button onClick={()=>set({focusRequest:(value.focusRequest||0)+1})}>聚焦所选设备</button>
 <fieldset><legend>叉车 · 后轮转向</legend><div className="asset-action-grid">{(['Idle','Drive','Steering','ForkInsert','Lift','Tilt','Carry','Lower','Release'] as Action[]).map((name,i)=><button key={name} aria-pressed={value.action===name} onClick={()=>action(name)}>{['静止','行驶','转向','插叉','起升','倾斜','携货','下降','释放'][i]}</button>)}</div>
 {([['lift','货叉起升 / m',0,2.5,.01],['steering','后轮转向 / rad',-.65,.65,.01],['tilt','门架倾斜 / rad',-.18,.12,.01],['extension','插叉前移 / m',0,.6,.01],['drive','测试位移 / m',0,3,.1]] as const).map(([key,label,min,max,step])=><label key={key}>{label}<input aria-label={label} type="range" min={min} max={max} step={step} value={value[key]} onChange={e=>set({[key]:Number(e.target.value)})}/><output>{value[key].toFixed(2)}</output></label>)}</fieldset>
 <fieldset><legend>货车与平台</legend><label>车厢内长<select aria-label="DEMO车厢内长" value={value.truckLength} onChange={e=>set({truckLength:Number(e.target.value)})}>{[4.2,6,9.6].map(n=><option key={n} value={n}>{n} m</option>)}</select></label><small>内宽2.40m · 内高2.50m · 地板{value.floorHeight.toFixed(2)}m</small><label>后门开启<input aria-label="DEMO车门开启" type="range" min={0} max={1} step={.01} value={value.door} onChange={e=>set({door:Number(e.target.value)})}/></label><div className="asset-action-grid">{[['初始',0,1.2],['升起',.30,1.2],['对接',value.floorHeight-1.2,0],['复位',0,1.2]].map(([label,lift,lip])=><button key={label} onClick={()=>set({selected:'DEMO-DOCK-01',dockLift:Number(lift),lipAngle:Number(lip)})}>{label}</button>)}</div></fieldset>
 <fieldset><legend>实例与回放测试</legend><label>测试物理件<select aria-label="DEMO货物实例数" value={value.count} onChange={e=>set({count:Number(e.target.value)})}>{[30,300,1000].map(n=><option key={n} value={n}>{n}件 / {Math.ceil(n/2)}条测试记录</option>)}</select></label><button onClick={()=>set({playing:!value.playing})}>{value.playing?'暂停机构演示':'播放机构演示'}</button><button onClick={()=>onChange({...DEFAULT_DEMO})}>重置测试模型</button></fieldset>
 {stats&&<details><summary>模型与性能检查</summary><dl>{[['车轮地面Y',stats.wheelGround],['车厢地板Y',stats.floorHeight],['搭板接触误差m',stats.dockError],['FPS',stats.fps],['Draw Calls',stats.drawCalls],['页面堆内存MB',stats.heapMB],['加载ms',stats.loadMs],['几何资源',stats.geometries],['纹理资源',stats.textures]].map(([label,n])=><React.Fragment key={label}><dt>{label}</dt><dd>{typeof n==='number'?n.toFixed(3):'浏览器未提供'}</dd></React.Fragment>)}</dl><output data-testid="asset-demo-metrics">{JSON.stringify(stats)}</output></details>}
 </aside>;
}
