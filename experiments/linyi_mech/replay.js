function app(){
const $=k=>document.getElementById(k);
const {world,configs,runs,enterprise,settings}=model;
const ops={scan:"收货量检",review:"异常复核",build:"组托",wrap:"缠膜贴标",move:"转运",refill:"补空托",dock:"靠台确认",load:"叉装入厢",secure:"固定复核"};
const byId=Object.fromEntries(world.units.map(u=>[u.id,u]));
let r,c,id,t=0,play=false,ticks=[],last=0;
const tm=s=>{const u=Math.floor(s)+28800;return (u>=86400?"次日 ":"")+[Math.floor(u/3600)%24,Math.floor(u/60)%60,u%60].map(v=>String(v).padStart(2,'0')).join(':')};
const min=s=>(s/60).toFixed(1), hrs=s=>(s/3600).toFixed(2);
const tripOf=k=>world.trucks.find(x=>x.id===k);
const active=e=>e.a<=t&&t<e.b;
const assigned=(e,k,i)=>e.resources.some(v=>v[0]===k&&(i===undefined||v[1]===i));
const node=(x,y,w,h,fill,stroke="#356177")=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="5" fill="${fill}" stroke="${stroke}"/>`;
const txt=(x,y,s,style="")=>`<text class="${style}" x="${x}" y="${y}">${s}</text>`;
const pallet=(x,y)=>`<use href="#box" x="${x}" y="${y}"/>`;
function compare(el,records){
 const hdr=['配置','岗位','实作人时','人工动作','车辆待装合计','每票入库至发车',el==='actual'?'首票至末车 / 分':'开班后末车 / 分','超 48 h','迟交票','待检峰值','最久待检 / 分'];
 const tbody=Object.entries(records).map(([k,l])=>{
  const z=l.summary, n=el==='actual'?model.coverage.ticket_count:world.orders.length;
  const a=[l.label||configs.find(q=>q.id===k).label,z.roster,hrs(z.labor_s),z.manual_jobs,min(z.truck_wait_s),min(z.dwell_s/n),min(z.end-(el==='actual'?model.coverage.start:0)),z.departure_48h_over,z.late_tickets];
  a.push(z.peak_before_inspection,min(z.max_time_to_inspection_s));
  return `<tr data-mode="${k}" class="${id===k?'sel':''}">${a.map((x,i)=>`<td class="${i===8&&x?'warn':''}">${x}</td>`).join("")}</tr>`
 }).join('');
 $(el).innerHTML='<table><thead><tr>'+hdr.map(s=>`<th>${s}</th>`).join('')+'</tr></thead><tbody>'+tbody+'</tbody></table>';
 if(el==='scores')$(el).querySelectorAll('tr[data-mode]').forEach(row=>row.onclick=()=>choose(row.dataset.mode,t));
}
function choose(k,at){
 stop();id=k;r=runs[id];c=configs.find(s=>s.id===k);
 $('scenarios').innerHTML=configs.map(x=>`<button data-mode="${x.id}" aria-pressed="${x.id===id}" class="${x.id===id?'on':''}">${x.label}</button>`).join('');
 $('scenarios').querySelectorAll('button').forEach(btn=>btn.onclick=()=>choose(btn.dataset.mode,t));
 const z=r.summary;
 $('cards').innerHTML=[['实作人时',hrs(z.labor_s),'按人员占用区间累计'],['人工动作',z.manual_jobs+' 次','含补托与固定复核'],['车辆待装',min(z.truck_wait_s)+' 分','8 趟合计，含等入场'],['末车离场',tm(z.end),'本班从 08:00 开始'],['迟交原票',z.late_tickets+' / 40','按构造的交接期限']].map(([a,b,d])=>`<section><small>${a}</small><strong>${b}</strong><small>${d}</small></section>`).join('');
 compare("scores",runs);compare("actual",enterprise);
 const cols=['车次','到场','齐货','车等货','货等车','齐备后等开工','靠台至离场','离场','交接','交接目标','迟交 / 分'];
 let car=0,goods=0,other=0;
 const lines=z.trip_log.map(q=>{
   const tr=tripOf(q.trip), d=q.staged-tr.arrival, wait=q.dock-Math.max(tr.arrival,q.staged);
   car+=Math.max(0,d);goods+=Math.max(0,-d);other+=wait;
   const v=[q.trip,tm(tr.arrival),tm(q.staged),min(Math.max(0,d)),min(Math.max(0,-d)),min(wait),min(q.depart-q.dock),tm(q.depart),tm(q.handoff),tm(q.due),min(q.late)];
   return '<tr>'+v.map((a,i)=>'<td class="'+(i===10&&q.late?'warn':'')+'">'+a+'</td>').join('')+'</tr>';
 });
 $('joins').innerHTML='<table><thead><tr>'+cols.map(s=>'<th>'+s+'</th>').join('')+'</tr></thead><tbody>'+lines.join('')+'</tbody></table>';
 $('joinTitle').textContent=c.label+' · 同步上方回放';
 $('joinSums').textContent='车等货 '+min(car)+' 分，齐备后仍等 '+min(other)+' 分，两项合计为车辆待装 '+min(car+other)+' 分。另有整批货等车 '+min(goods)+' 分，按趟累计。';
 ticks=Array.from(new Set([0,...r.events.flatMap(e=>e.drop?[e.a,e.b,e.drop]:[e.a,e.b]),...(c.outage||[]),...world.units.map(u=>u.at),...world.trucks.map(q=>q.arrival)])).sort((a,b)=>a-b);
 $('time').max=z.end;$('last').textContent=tm(z.end).slice(0,5);
 $('scanTitle').textContent=c.auto?'扫码 · 量方 · 称重':'人工收货 · 量检';
 $('packTitle').textContent=c.auto?'供托　/　机械臂码托　/　缠膜贴标':'供托　/　人工组托　/　辅助缠膜';
 seek(at);
}
function paint(){
 const ev=r.events, working=ev.filter(active), loaded=ev.filter(e=>e.op==='load'&&e.b<=t);
 const busy=(k,i)=>working.find(e=>assigned(e,k,i));
 const occ=k=>r.intervals.filter(v=>v[0]===k&&v[3]<=t&&t<v[4]);
 const off=c.outage&&t>=c.outage[0]&&t<c.outage[1];
 $('now').textContent=tm(t);$('time').value=Math.floor(t);
 $('progress').textContent=`已装 ${loaded.length} / ${world.units.length} 托　已发 ${Object.values(r.depart).filter(v=>v<=t).length} / 8 趟`;
 const queue=world.units.filter(u=>u.at<=t&&!ev.some(e=>e.op==='scan'&&e.w===u.id&&e.a<=t)).sort((a,b)=>a.at-b.at);
 $('arrivals').textContent=`已到 ${world.orders.filter(o=>o.at<=t).length} 票　·　待量检 ${queue.length} 托批`;
 $('pending').textContent=queue.length+' 托批　·　全班峰值 '+r.summary.peak_before_inspection;
 $('qi').innerHTML=queue.map(v=>`<span title="${v.id}" style="border-radius:2px;width:12px;height:15px;background:${v.ready?'#68d7c3':'#edb565'}"></span>`).join('');
 $('age').textContent=queue.length?'目前等得最久的 '+queue[0].id+' 已待检 '+min(t-queue[0].at)+' 分钟。':'当前没有排队等待量检的货物。';
 $('trucks').textContent=`在场 ${world.trucks.filter(x=>x.arrival<=t&&r.depart[x.id]>t).length} 车　·　等车位占用 ${occ('yard').length} / 2`;
 const built=ev.filter(e=>e.op==='build'&&e.a<=t).length;
 const filled=ev.filter(e=>e.op==='refill'&&e.b<=t).length;
 const tog=working.find(e=>e.op==='refill');
 $('branch').textContent=`空托 ${settings.seconds.empty_supply_lot*(1+filled)-built} 张　${tog?'叉车补位中':'已补 '+filled+' 次'}`;
 let svg='';
 const block=(x,y,w,h,label,a,on=!!a)=>node(x,y,w,h,on?'#125453':'#224354',on?'#4bcbab':'#396378')+txt(x+8,y+18,label,on?'active':'')+txt(x+8,y+37,a||'待命','sub');
 let review=busy('review');
 svg+=block(306,345,141,48,'人工复核席',review?.w);
 const alt=busy("bench");
 if(c.separate_bench)svg+=block(306,403,141,52,"独立辅台",alt?.w);
 else svg+=txt(310,420,'超差复测 / 分流','sub')+txt(310,443,'完成 '+ev.filter(e=>e.op==='review'&&e.b<=t).length+' 次','sub');
 const scans=working.filter(e=>e.op==='scan');
 svg+=block(34,345,163,51,c.auto?'自动量检门':'收货量检台',scans.map(e=>e.w).join(' '));
 for(const e of scans)palletFlow(e);
 function palletFlow(e){svg+=pallet(56+160*(t-e.a)/(e.b-e.a),425)}
 const packs=working.filter(e=>assigned(e,'arm')),films=working.filter(e=>e.op==='wrap');
 svg+=block(35,161,108,70,c.auto?'拆盘供托':'空托位',tog?'补空托':'余 '+(8*(filled+1)-built)+' 张',!!tog);
 svg+=block(152,161,140,70,off?'计划停机':c.auto?'机械臂':'配托工位',off?'08:15–08:30':packs.map(e=>e.w).join(' '),!off&&!!packs.length);
 svg+=block(301,161,142,70,c.auto?'缠膜贴标机':'缠膜工位',films.map(e=>e.w).join(' '));
 if(packs.length){
  const a=packs[0],z=(t-a.a)/(a.b-a.a);
  if(c.auto){
   const angle=Math.PI*(.15+.7*(.5+.5*Math.cos(z*Math.PI*2*byId[a.w].pieces)));
   const x=220+47*Math.cos(angle),y=226-15*Math.sin(angle);
   svg+=`<path d="M220 226 L220 213 L${x} ${y}" stroke="#ffbd65" stroke-linecap="round" stroke-width="6" fill="none"/><circle cx="${x}" cy="${y}" r="5" fill="#f7d589"/>`;
  }else svg+=pallet(221,216)
 }
 if(films.length)svg+=pallet(373,216);
 let left=0;
 for(let i=0;i<2;i++){
   const x=538+i*124;
   const e=occ('dock').find(s=>s[1]===i),work=e&&working.find(a=>a.trip===e[2]&&a.bay===i);
   if(!e)svg+=block(x,46,119,53,'N'+(i+1),'空闲',false);
   else {
    const a=tripOf(e[2]),cnt=loaded.filter(q=>q.trip===a.id).length;
    svg+=block(x,46,119,53,'N'+(i+1)+'  '+a.id+'  '+cnt+'/'+a.layout.length,work?ops[work.op]:'等待人员',true);
    if(work?.op==='load')svg+=`<use href="#fork" transform="translate(${x+98} 82) scale(.65)"/>`;
   }
 }
 const point=i=>[547+(i%2)*122,i<4?151+45*Math.floor(i/2):341+54*Math.floor((i-4)/2)];
 for(const [i,tr] of world.trucks.entries()){
  const [x,y]=point(i), num=ev.filter(e=>e.op==='move'&&e.trip===tr.id&&e.drop<=t).length-loaded.filter(e=>e.trip===tr.id).length;
  left+=num;
  svg+=node(x,y,111,40,num?'#155357':'#203e51')+txt(x+8,y+16,tr.id+' · '+tr.stop.slice(0,3),num?'active':'sub')+txt(x+81,y+27,num,'count');
  for(let q=0;q<num;q++)svg+=node(x+8+q*10,y+24,8,8,'#ffc16c','none');
 }
 svg+=txt(542,466,'在位 '+left+' 托　/　每格预留 12 托位','sub');
 const cross=occ('crossing')[0];
 svg+=node(476,258,36,38,cross?'#936533':'#265165',cross?'#f3bd73':'#608399')+txt(483,282,cross?'占用':'通行','sub');
 for(const e of working.filter(q=>q.op==='move')){
  const [sx,sy]=point(world.trucks.findIndex(q=>q.id===e.trip)),back=t>=e.drop;
  const [ca,cb]=e.cross[back?1:0];
  let points=[[430,217],[447,277],[475,277],[513,277],[521,277],[521,sy+20],[sx+10,sy+20]];
  if(byId[e.w].ready)points[0]=[429,75];
  if(back)points.reverse();
  const a=back?e.drop:e.a,b=back?e.b:e.drop;
  const m=back?3:2;
  let path,frac;
  if(t<ca){path=points.slice(0,m+1);frac=(t-a)/(ca-a)}
  else if(t<cb){path=points.slice(m,m+2);frac=(t-ca)/(cb-ca)}
  else{path=points.slice(m+1);frac=(t-cb)/(b-cb)}
  const u=frac*(path.length-1), j=Math.min(path.length-2,Math.floor(u));
  let [x,y]=path[j].map((v,i)=>v+(path[j+1][i]-v)*(u-j));
  const ident=e.resources.find(a=>a[0]==='cart')[1];
  svg+=node(x-15,y-12,30,24,back?'#7294bb':'#19c7a2','#f3fcff');
  if(!back)svg+=pallet(x,y);
  svg+=txt(x-7,y-17,(c.auto?'R':'C')+(ident+1),'warm')
 }
 if(tog)svg+='<use href="#fork" transform="translate(60 219) scale(.8)"/>';
 $('motion').innerHTML=svg;
 let used=working.filter(e=>assigned(e,'person')).length;
 $('busy').textContent=used+' / '+c.workers+' 岗作业中';
 let deck='';
 for(const [k,n,label] of [['person',c.workers,'岗位'],['cart',2,c.auto?'搬运车':'电动拖车'],['lift',2,'叉车']]){
  for(let i=0;i<n;i++){
   const e=busy(k,i);
   deck+='<div class="task"><b class="'+(e?'work':'')+'">'+label+' '+(i+1)+'</b><span>'+(e?(e.drop&&t>=e.drop?'空返':ops[e.op])+' '+(e.unit||e.w):'空闲')+'</span><em>'+(e?Math.ceil(e.b-t)+' 秒':'')+'</em></div>';
  }
 }
 $('deck').innerHTML=deck;
 for(const [k,n,max] of [['inlet','in',settings.site.input_batches],['output','out',settings.site.finished]]){
   const ct=occ(k).length;$(n+'Bar').style.width=100*ct/max+'%';$(n+'Count').textContent=ct+' / '+max;
 }
 $('focus').innerHTML=off?'<strong>码托单元停机</strong>　'+(c.separate_bench?'可由独立辅台接手，仍需占用人员。':'等待 08:30 恢复，已成托货可继续发运。'):(review?'异常复核中　'+review.w+'　等待人工复测后才可继续。':cross?'路口独占　'+cross[2]+'　载货与空返均计入路权。':'箱件经组托与缠膜，合格整托可绕行，异常留给人工复核。');
 trace();
}
function trace(){
 const u=byId[$('trip').value], tr=tripOf(u.trip), end=r.summary.trip_log.find(v=>v.trip===u.trip);
 $('traceInfo').textContent=u.trip+' · '+tr.stop+' · '+u.pieces+' 件 · '+(u.weight_g/1000).toFixed(1)+' kg　'+(u.ready?'整托直通':'箱件组托');
 const rows=r.events.filter(e=>e.w===u.id||e.unit===u.id||(e.w===u.trip&&e.op==='secure'));
 $('track').innerHTML=rows.map(e=>{
  const stop=e.drop||e.b;
  return '<div class="trace '+(t<e.a?'next':t<stop?'active':'done')+'"><span>'+(assigned(e,'bench')?'辅台组托':ops[e.op])+'</span><time>'+tm(e.a)+' – '+tm(stop)+'</time></div>'
 }).join('');
 $('promise').textContent='该趟全程结果　'+tm(end.handoff)+' 交接，目标 '+tm(end.due)+(end.late>0?'，晚 '+min(end.late)+' 分钟。':'，按时。');
 const f=370/tr.box_mm[0],h=f*tr.box_mm[1],y=(140-h)/2;
 const put=new Set(r.events.filter(e=>e.trip===tr.id&&e.op==='load'&&e.b<=t).map(e=>e.unit));
 $('cargoTitle').textContent=tr.id+'　'+tr.model+'　已装 '+put.size+' / '+tr.layout.length;
 $('cargo').innerHTML=node(9,y,370,h,'#edf3f6','#71899b')+tr.layout.map(([key,idx,l,w],i)=>{
  const [x0,y0,dx,dy]=[9+f*l,y+f*w,f*byId[key].mm[0],f*byId[key].mm[1]];
  return `<rect x="${x0+1.5}" y="${y0+1.5}" width="${dx-3}" height="${dy-3}" rx="3" fill="${put.has(key)?'#8ddbcc':'#cfdee7'}" stroke="${key===u.id?'#c55d0b':'#9ab4c3'}" stroke-width="${key===u.id?3:1}"/><text x="${x0+dx/2}" y="${y0+dy/2+4}" text-anchor="middle" style="fill:#18394a">${i+1}</text>`;
 }).join('');
}
function seek(n){t=Math.min(r.summary.end,Math.max(0,n));paint()}
function stop(){play=false;$('go').textContent='播放'}
function frame(ms){
 if(!play)return;
 if(ms-last>=65){
   seek(t+Math.min(ms-last,300)/1000*Number($('speed').value));last=ms;
   if(t>=r.summary.end)stop();
 }
 if(play)requestAnimationFrame(frame);
}
$('go').onclick=()=>{if(play){stop();return}if(t>=r.summary.end)seek(0);play=true;last=performance.now();$('go').textContent='暂停';requestAnimationFrame(frame)};
$('time').oninput=()=>{stop();seek(Number($('time').value))};
$('back').onclick=()=>{stop();seek(ticks.filter(v=>v<t).pop()??0)};
$('next').onclick=()=>{stop();seek(ticks.find(v=>v>t)??r.summary.end)};
$('home').onclick=()=>{stop();seek(0)};
$('skip').onclick=()=>{stop();seek(r.events.find(e=>e.op==='load').a)};
$('trip').innerHTML=world.units.map(u=>`<option>${u.id}</option>`).join('');
$('trip').value="S004.1";$('trip').onchange=trace;
$('jump').onclick=()=>{stop();const e=r.events.find(z=>z.w===$('trip').value&&z.op==='move');seek(e.cross[0][0]+2)};
$('wage').value=settings.money.default_loaded_labor_yuan_h;
$('extra').value=settings.money.illustrative_extra_equipment_yuan_shift;
function finance(){
 const w=$('wage').valueAsNumber,v=$('extra').valueAsNumber;
 if(!Number.isFinite(w+v)||Math.min(w,v)<0){$('saving').textContent="请填写非负的人工和设备成本。";return}
 const ceiling=w*settings.money.assumed_shift_hours*(runs.M4.summary.roster-runs.A2.summary.roster);
 $('saving').textContent='每班人工成本差 '+ceiling.toFixed(2)+' 元，扣除新增设备支出后差额 '+(ceiling-v).toFixed(2)+' 元。此处只算两项成本，需另外核对时效和有效排班。';
}
$('extra').oninput=$('wage').oninput=finance;
$('coverage').textContent='2026 年 4 月 1 日，1,399 票原票中选用 '+model.coverage.ticket_count+' 票、'+model.coverage.pieces+' 件、8 个网点。从首笔估计入库计到末车离场。可用岗位是并发上限，跨班轮换尚未计价。';
const names={scan:'常规量检',build:'人工组托',wrap:'常规缠膜',move:'人工驾驶转运',one_cart:'只留 1 辆搬运车',slower:'自动工序用时增加'};
const checks=Array.from(document.querySelectorAll(".selector input"));
function combos(){
 const n=Number($("pool").value), mask=checks.reduce((a,c)=>a+(c.checked?Number(c.value):0),0);
 const active=m=>["量检","码托","缠膜","转运"].filter((label,i)=>m&(1<<i));
 const rows=model.matrix.filter(x=>x.workers===n).sort((x,y)=>active(x.mask).length-active(y.mask).length||x.mask-y.mask);
 const z=rows.find(x=>x.mask===mask), hits=rows.filter(x=>!x.late_tickets&&!x.departure_48h_over);
 $("mixdata").className=z.late_tickets?"late":"";
 $("mixdata").textContent=n+' 岗 · '+(active(mask).join('、')||'全常规工序')+'　实作 '+hrs(z.labor_s)+' 人时　车辆待装合计 '+min(z.truck_wait_s)+' 分　迟交 '+z.late_tickets+' / 40 票　'+(z.min_slack_s<0?'最迟超出 ':'最小余量 ')+min(Math.abs(z.min_slack_s))+' 分　待检峰值 '+z.peak_before_inspection+' 托批';
 $("combinations").innerHTML=rows.map(x=>`<button class="${x.late_tickets?'miss':'good'}" data-mask="${x.mask}" aria-pressed="${mask===x.mask}">${active(x.mask).join('·')||'全常规工序'}<br><b>${x.late_tickets?'迟交 '+x.late_tickets+' 票':'全部按时'}</b>　${hrs(x.labor_s)} 人时</button>`).join("");
 $("combinations").querySelectorAll('button').forEach(b=>b.onclick=()=>{checks.forEach(q=>q.checked=!!(Number(b.dataset.mask)&Number(q.value)));combos()});
 $("fewest").textContent=hits.length?n+' 岗下有 '+hits.length+' 种组合全部按时，最少需替换 '+active(hits[0].mask).length+' 道工序。':n+' 岗下这 16 种组合均有迟交。';
}
checks.forEach(q=>q.onchange=combos);$("pool").onchange=combos;combos();
compare('variants',{A2:runs.A2,...Object.fromEntries(Object.entries(model.sensitivity).map(([k,summary])=>[k,{summary,label:names[k]}]))});
choose("A2",1190);finance();
}
app();
