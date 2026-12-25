const $=id=>document.getElementById(id);
const {config:C, fixtures:F}=JSON.parse($('dataset').textContent);
const money=x=>x.toLocaleString('zh-CN',{maximumFractionDigits:2});
const label=q=>C.lanes[q.line].stops[q.stop].name+' · '+q.owner+' · '+F.goods[q.kind].name;
let D, line, q, preview, chosen, pendingAction;
const standardCaption=$('caption').textContent;
function select(l,stop=0,owner='甲',kind=0){
  line=l;
  $('stop').innerHTML=C.lanes[line].stops.map((a,i)=>'<option value="'+i+'">'+a.name+'</option>').join('');
  $('stop').value=stop; $('owner').value=owner; $('kind').value=kind;
  q=D.queue(line,stop,owner,kind);preview=chosen=null;render();
}
function openGroup(key){
  const group=D.s.queues[key];
  $('filter').value='';
  select(group.line,group.stop,group.owner,group.kind);
}
function list(){
  const f=$('filter').value.trim().toLowerCase();
  const groups=D.groups(),busy=new Set(groups.map(g=>g.line));
  const day=D.s.mode==='day';
  $('caption').textContent=day?'可配票数按方向合计，约车仍按站点和货主分开。橙点表示未完成。带 * 的方向只给假设票。':standardCaption;
  $('mode').hidden=!day;
  $('mode').style.display=day?'flex':'none';
  if(day){
    const next=D.s.waves[0];
    $('mode').textContent='模拟一天 · 25 线分时均值，3 线假设。各线初始按首站、甲、标准托盘收货。'+
      (next?'下批 '+D.time(next.at)+' 入库，推进时间继续集货。':'当日自动收货结束，可继续调度。');
  }
  $('lanes').innerHTML=C.lanes.map((a,i)=>{
    if(![a.name,a.id,...a.stops.map(t=>t.name)].join(' ').toLowerCase().includes(f))return '';
    const count=groups.filter(g=>g.line===i).reduce((n,g)=>n+g.ready.length,0);
    const info=day?'可配 '+count+(a.hours?'':' *'):(a.july?(a.july/21).toFixed(1)+' 票':'待校准');
    return '<button class="'+(busy.has(i)?'busy':'')+'" aria-pressed="'+(line===i)+'" data-lane="'+i+'"><b>'+a.name+'</b><small>'+a.id+'　'+info+'</small></button>';
  }).join('')||'未找到方向';
}
function run(fn){
  try{fn();render()}catch(e){$('notice').textContent=e.message}
}
function render(){
  const l=C.lanes[line],s=D.s,a=D.active(q), own=D.trucks(q);
  const c=D.capacity(),k=F.goods[q.kind], stop=l.stops[q.stop];
  D.audit();list();
  $('notice').textContent='';$('confirm').checked=false;
  $('now').textContent=D.time(s.now);
  $('title').textContent='临沂 → '+l.name;
  $('level').textContent=l.id+' · '+l.level;
  $('stats').innerHTML='21 天入库 <b>'+(l.july?money(l.july)+' 票':'缺样本')+'</b>　4 月 1 日方向匹配 <b>'+l.apr+' 票</b>';
  $('history').textContent='当前交接标签「'+stop.name+'」匹配 '+stop.apr+' 票。仅供参考，未计入演练。';
  const peak=l.hours?Math.max(...l.hours):0;
  $('hist').innerHTML=l.hours?l.hours.map((v,i)=>'<i class="'+(v===peak?'peak':'')+'" title="'+i+' 时 · '+v+' 票" style="height:'+100*v/peak+'%"></i>').join(''):'<small>没有同口径的入库时钟</small>';
  $('peak').textContent=peak?'入库高峰 '+l.hours.indexOf(peak)+' 时 · 累计 '+peak+' 票':'不套用其他线路';
  $('fee').value=q.fee;$('price').disabled=$('fee').disabled=!!a;
  $('complete').disabled=!q.pending.length;
  const stats={'待齐':q.pending.length,'可配':q.ready.length,'预留':a?.reserved.length||0,
    '装封中':own.reduce((n,t)=>n+(t.loaded?.length||0),0),'已发':q.sent.length};
  const left=[...q.pending,...q.ready,...(a?.reserved||[])];
  const remaining=left.length?C.gate.deadlineH*3600-s.now+Math.min(...left.map(o=>o.scan)):null;
  $('counts').innerHTML=Object.entries(stats).map(([name,v])=>'<div><span>'+name+'</span><b>'+v+'</b></div>').join('');
  $('alert').textContent=remaining===null?'':remaining<=0?'已到或超过 48 小时，立即人工处理':remaining<=7200?'剩余不足或等于 2 小时，核实车辆、排队与装车时间':'';
  $('spec').textContent='每票 '+k.units+' 个单元 · 单元 '+k.size.join('×')+' mm / '+k.kg+' kg · '+(k.bearing?'顶部限载 '+k.bearing+' kg':'禁止受压')+(remaining===null?'':' · 最早截止 '+D.time(remaining+s.now));
  $('tariff').textContent=l.priceSource+' · 金额单位为元';
  const {best:recommended,byTruck}=D.options(q);
  const best=byTruck[chosen]?.canBook?byTruck[chosen]:recommended;
  const inWork=own.find(t=>t.loaded);
  const current=a?a.i:best?.i;
  $('offers').innerHTML=byTruck.map(v=>'<tr class="'+(v.i===current?'pick':'')+'"><td>'+C.trucks[v.i]+'</td>'+
    (a&&a.i!==v.i?'<td colspan="7">已预约其他车型，改车先撤约</td>':
      '<td>'+v.n+' 票</td><td>'+(v.kg/1000).toFixed(2)+' t</td><td>'+v.m3.toFixed(1)+' m³</td><td>'+money(v.quote)+'</td><td>'+(v.n?money(v.margin):'—')+'</td><td>'+v.reason+'</td><td><button data-preview="'+v.i+'" '+(v.n?'':'disabled')+'>看装序</button> '+
      (v.canBook&&!inWork?'<button data-pick="'+v.i+'" '+(current===v.i?'disabled':'')+'>'+(v===recommended?'推荐':current===v.i?'已选':'改选')+'</button>':'')+'</td>')+'</tr>').join('');
  const action=(caption,fn)=>{$('action').textContent=caption;$('action').disabled=!fn;pendingAction=fn};
  $('cancel').disabled=!a;$('verify').style.display='none';
  const hint=$('hint');
  hint.className='';

  const oldest=D.priority()[0];
  if(a){
    const v=byTruck[a.i];
    if(a.state==='预约'){
      hint.textContent='#'+a.id+' 已确认，预留 '+a.reserved.length+' 票。预计 '+D.time(a.eta)+' 到仓。可继续收货或切换其他专线。';
      action('推进到车辆抵达',()=>D.advance(a.eta-s.now));
    }else if(D.status(q)==='可开装'){
      hint.textContent='车辆已到，复核后可装 '+v.n+' 票，其中补配 '+(v.n-a.reserved.length)+' 票。使用 '+c.free[0]+' 号台。'+(v.margin<C.gate.minMargin?'贡献未达目标，按票龄提示，需人工确认。':'');
      $('verify').style.display='flex';
      action('确认开装',()=>D.start(q,$('confirm').checked));
    }else{
      hint.textContent='#'+a.id+' 到仓待装 · '+D.status(q)+'。已计等待费 '+money(v.waitFee)+' 元。';
      if(oldest && oldest!==a)action('查看队首车辆',()=>openGroup(oldest.key));
      else action('等待复核',null);
    }
  }else if(inWork){
    const target=inWork.state==='装车'?inWork.end:inWork.depart;
    hint.textContent='#'+inWork.id+' 正在'+inWork.state+'，'+inWork.loaded.length+' 票已锁定。新货留下一车。预计 '+D.time(inWork.depart)+' 离场。';
    action(inWork.state==='装车'?'推进到装车完成':'完成封车并离场',()=>D.advance(target-s.now));
  }else if(best){
    hint.className=best.margin>=C.gate.minMargin?'ok':'';
    hint.textContent=(best===recommended?'建议约 ':'手动改选 ')+C.trucks[best.i]+'车，装 '+best.n+' 票，余 '+(q.ready.length-best.n)+' 票。'+best.reason+'。'+(best.margin<C.gate.minMargin?'贡献低于目标，确认前核对。':'同等票数优先较低报价。');
    action('确认预约 '+C.trucks[best.i],()=>D.book(q,best.i));
  }else if(q.ready.length){
    hint.textContent=byTruck.some(v=>v.risk)?'有逾时风险，请人工处理。不会把超时货标为合规。':'继续集货。先看本组是否达到预约数量或等待条件，再看试装后的载量与贡献。可加货或推进时间。';
    action('暂不叫车',null);
  }else{
    hint.textContent=q.pending.length?'待齐货不能占用车辆，补齐后重新试装。':q.sent.length?'该组已发完，可查看记录或继续收货。':'本组还没有可装货物。点击上方「齐货 +30 票」开始。';
    action(q.pending.length?'待齐货':'等待到货',null);
  }
  const show=byTruck[a?.i??preview??best?.i??0];
  if(inWork&&!a){
    draw(inWork.i,inWork.loaded,F.plans[q.kind][inWork.i][inWork.loaded.length]);
  }else draw(show.i,show.selected,show.layout);
  $('crew').textContent='班组 '+c.loading+' / '+c.team+' 占用 · 周转位余 '+c.slots+' / '+C.warehouse.transferSlots;
  $('docks').innerHTML=Array.from({length:C.warehouse.docks},(_,i)=>{
    const t=c.busy.find(t=>t.dock===i+1);
    return '<div class="'+(t?'occupied':'')+'"><b>'+(i+1)+' 号台 · '+(t?t.state:'空闲')+'</b>'+(t?'#'+t.id+' '+C.lanes[s.queues[t.key].line].name:'可用叉车 2 台')+'</div>';
  }).join('');
  const waiting=D.groups(), shipped=s.trucks.filter(t=>t.state==='离场');
  $('total').textContent='全仓共 '+s.seq+' 票 · 已发 '+shipped.length+' 趟 / '+shipped.reduce((n,t)=>n+t.loaded.length,0)+' 票 · 活动队列 '+waiting.length+' 个。点击下方切换。';
  const keys=D.priority().map(t=>t.key);
  $('queues').innerHTML=waiting.sort((a,b)=>(keys.indexOf(a.key)+1||999)-(keys.indexOf(b.key)+1||999)).map(group=>{
    const t=D.trucks(group)[0];
    return '<button data-open="'+group.key+'">'+label(group)+(t?'　#'+t.id+' '+t.state:D.options(group).best?'　可约车':'　等货')+'</button>';
  }).join('');
  $('log').innerHTML=s.logs.slice(0,18).map(r=>'<p><small>'+r.time+' · '+r.group+'</small>　'+r.description+'</p>').join('')||'待接货';
}
function draw(i,selected,plan){
  if(!plan){$('evidence').textContent='暂无候选装序。';return}
  const rows=plan.order.map(([id,x,y,z],r)=>{
    const [n,u]=id.split('-').map(Number);
    return '<tr><td>'+(r+1)+'</td><td>票 '+selected[n-1].id+' / '+(u+1)+'</td><td>'+x.toFixed(3)+'</td><td>'+y.toFixed(3)+'</td><td>'+z.toFixed(3)+'</td></tr>';
  }).join('');
  $('evidence').innerHTML='<p>'+C.trucks[i]+' · '+selected.length+' 票 · '+plan.order.length+' 单元。坐标单位为厘米，后门为 X=0。采用已验装的固定样例，实际轴荷、固定及人员作业安全另核。'+(plan.reminders.length?plan.reminders.join('、')+' 仅提示。':'')+'</p><div class="layout"><table><tr><th>装序</th><th>票号 / 单元</th><th>X</th><th>Y</th><th>Z</th></tr>'+rows+'</table></div>';
}
function init(mode){
  D=createDesk(C,F);
  $('filter').value='';
  if(mode==='example'){
    const item=D.queue(3,0,'甲',0);D.add(item,30);
  }
  if(mode==='busy'){
    for(const idx of [3,0,1,2,5]){
      const item=D.queue(idx,0,'甲',0);
      D.income(item,600);D.add(item,30);D.book(item,D.options(item).best.i);
    }
    D.advance(1800);
  }
  if(mode==='day')D.openDay();
  select(mode==='day'?5:3);
}
$('kind').innerHTML=F.goods.map((v,i)=>'<option value="'+i+'">'+v.name+'</option>').join('');
$('filter').oninput=list;
$('lanes').onclick=e=>{const b=e.target.closest('[data-lane]');if(b)select(+b.dataset.lane)};
for(const id of ['stop','owner','kind'])$(id).onchange=()=>select(line,+$('stop').value,$('owner').value,+$('kind').value);
$('queues').onclick=e=>{const b=e.target.closest('[data-open]');if(b)openGroup(b.dataset.open)};
$('offers').onclick=e=>{
  const choice=e.target.closest('[data-pick]');
  if(choice){chosen=+choice.dataset.pick;preview=null;render();return}
  const b=e.target.closest('[data-preview]');if(!b)return;preview=+b.dataset.preview;const v=D.evaluate(q,preview);draw(preview,v.selected,v.layout);$('layout').open=true};
const actions={receive:()=>D.add(q,30),six:()=>D.add(q,6),one:()=>D.add(q,1),pending:()=>D.add(q,1,false),complete:()=>D.ready(q),
  price:()=>D.income(q,$('fee').valueAsNumber),five:()=>D.advance(300),half:()=>D.advance(1800),long:()=>D.advance(36000),
  cancel:()=>D.cancel(q),action:()=>pendingAction()};
for(const [key,fn]of Object.entries(actions))$(key).onclick=()=>run(()=>{preview=chosen=null;fn()});
for(const [key,mode] of [['reset','empty'],['demo','busy'],['day','day'],['example','example']])$(key).onclick=()=>{
  if(!D.s.logs.length||confirm('切换示例会清空当前页面的演练记录。确定继续？'))init(mode);
};
$('save').onclick=()=>{
  D.audit();
  const file=new Blob([JSON.stringify({config:C,state:D.s,scope:'模拟操作记录。源数据为汇总，载货为模板。'},null,2)],{type:'application/json'});
  const u=URL.createObjectURL(file),a=document.createElement('a');a.href=u;a.download='临沂28线_演练记录.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),3000);
};
init('day');
