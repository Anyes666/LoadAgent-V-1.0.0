"use strict";
const DATA=JSON.parse(document.getElementById("evidence").textContent);
const $=id=>document.getElementById(id);
const methods=DATA.names;
const levels=["3","100","10"].filter(n=>DATA.rows[n]);
const pairs=["G1_E1","R_E1","E1_E2","G1_G2","G1_E2","G1_R","G2_E2","R_G2","R_E2","E1_G2"];
const colors=["#8fc9bc","#deb879","#a5bde5","#ecaa99","#97c8d3","#c1d59c","#bfafdc","#d6c3ac","#90c896","#cfb2c6"];
const kind={SEND:"发车",WAIT:"主动等货",EMPTY:"无已齐货",NO_BUDGET:"车额用尽",BLOCKED:"未取得合格清单"};
const actionText={EMPTY:"·",WAIT:"等",BLOCKED:"阻",NO_BUDGET:"缺"};
const slotLabel=i=>"第 "+i+" 班";
const label=a=>a+" "+methods[a];
const choice=(a,b)=>new Option(b,a);
const fileName=n=>n+" 型 · "+DATA.reports[n].label;
const change=(e,z)=>e.status!==z.status||e.sent.join(",")!==z.sent.join(",")||e.exit!==z.exit;
const stamp=s=>s==null?"—":Math.floor(s/3600)+" 时 "+String(Math.floor(s%3600/60)).padStart(2,"0")+" 分 "+String(Math.floor(s%60)).padStart(2,"0")+" 秒";
const delta=s=>s==null?"—":s===0?"0 秒":(s>0?"+":"−")+Math.abs(s).toLocaleString("zh-CN",{maximumFractionDigits:2})+" 秒";
const chip=(s,alert=false)=>'<span class="tag'+(alert?' neg':'')+'">'+s+'</span>';
const tag=a=>'<span class="id">'+a+'</span>'+methods[a];
let level=levels[0], left="G1", right="E1", at=0, selected, list=[], changes=[];
for (const p of pairs) {
 const [a,b]=p.split("_");
 $("pair").add(choice(p,label(a)+" → "+label(b)));
}
for(const n of levels) $("stratum").add(choice(n,fileName(n)));
function comparison(){
 [left,right]=$("pair").value.split("_");
 const table=$("comparison");
 table.innerHTML=levels.map(n=>{
  const r=DATA.reports[n],p=r.all[$("pair").value],t=p.trip_counts;
  return '<tr class="'+(n===level?"selected":"")+'"><td><button class="pick" data-level="'+n+'" aria-pressed="'+(n===level)+'">'+fileName(n)+'</button></td><td>'+p.n+' / '+r.check.combinations+'</td><td>'+p.both+' 份</td><td class="'+(p.lost?"bad":"")+'">'+p.lost+' 票</td><td>'+(p.n?t[left]+' → '+t[right]:"—")+'</td><td class="metric '+(p.mean_s>0?"good":p.mean_s<0?"bad":"")+'">'+delta(p.mean_s)+'</td><td>'+(p.n?p.longest_worse.length+' 批':"—")+'</td></tr>';
 }).join("");
 table.querySelectorAll("button").forEach(btn=>btn.onclick=()=>{
  if(level!==btn.dataset.level){level=btn.dataset.level;$("scope").value="all";doLevel()}
  $("cases").scrollIntoView({block:"start"});
 });
}
function shifts(record){
 const x=record.methods[left],y=record.methods[right];
 if(!x.full||!y.full)return [];
 const departed=m=>new Map(m.timeline.flatMap(e=>e.sent.map(i=>[i,e])));
 const a=departed(x),b=departed(y);
 return [...a].map(([i,e])=>({ticket:i,delay:b.get(i).exit-e.exit,from:e.slot,to:b.get(i).slot}))
 .sort((l,r)=>r.delay-l.delay||l.ticket-r.ticket);
}
function doLevel(){
 $("stratum").value=level;
 comparison();
 $("which").textContent=fileName(level)+"　 /　"+label(left)+" 与 "+label(right);
 const r=DATA.reports[level],p=r.all[$("pair").value];
 const m=p.moves;
 $("shift").textContent=p.n?"本档共同发完的货中，"+m.earlier+" 票早走，"+m.same+" 票不变，"+m.later+" 票晚走。其中 "+m.later_at_least_4h+" 票多等至少 4 小时。":"本档没有双方都发完的批次。";
 const worst=Object.keys(DATA.rows[level]).sort().map(k=>({k,item:shifts(DATA.rows[level][k])[0]}))
  .filter(x=>x.item?.delay>0).sort((a,b)=>b.item.delay-a.item.delay)[0];
 $("largest").hidden=!worst;
 if(worst){
  $("largest").textContent="看 "+worst.k+" 第 "+worst.item.ticket+" 票的最大延后";
  $("largest").onclick=()=>{
   $("scope").value="all";doLevel();$("batch").value=worst.k;showCase();pickSlot(worst.item.from);
   $("summary").scrollIntoView({block:"start"});
  };
 }
 $("status").innerHTML=chip("改变发车安排 "+p.differences.length+" 批")+chip("新增未发 "+p.lost+" 票",p.lost>0)+chip("双段完整 "+p.both+" 份",p.both<10);
 const filter=$("scope").value;
 list=Object.keys(DATA.rows[level]).sort().filter(k=>{
  const m=DATA.rows[level][k].methods,full=m[left].full&&m[right].full;
  return filter==="all" || (filter==="full"&&full) || (filter==="failed"&&!full) || (filter==="diff"&&p.differences.includes(k));
 });
 $("batch").replaceChildren(...list.map(k=>{
  const m=DATA.rows[level][k].methods,issue=m[left].left.length||m[right].left.length;
  return choice(k,k+(p.differences.includes(k)?" · 有变化":"")+(issue?" · 未发完":""));
 }));
 $("workspace").hidden=!list.length;
 $("batch").disabled=!list.length;
 $("prev").disabled=$("next").disabled=list.length<2;
 $("explanation").textContent=list.length?"":"这一档没有符合当前筛选的批次。切换到全部有效批可查看原记录。";
 if(!list.length)return;
 const preferred=list.find(k=>p.differences.includes(k))||list.find(k=>DATA.rows[level][k].methods[left].full)||list[0];
 $("batch").value=preferred;
 showCase();
}
function brief(a,m){
 const metric=(name,val)=>'<div><strong>'+val+'</strong><span>'+name+'</span></div>';
 const missing=m.left.length?'<details><summary>查看 '+m.left.length+' 票未发货物</summary><p class="small">'+m.left.join("、")+'</p></details>':"";
 return '<div class="compare"><div class="line"><h3>'+tag(a)+'</h3>'+chip(m.full?"全部按时发完":m.left.length+" 票未发",!m.full)+'</div><div class="time">'+metric("实际发车",m.trips+" 趟")+metric("平均等待",m.full?stamp(Math.round(m.mean_s)):"—")+metric("主动等货",m.holds+" 次")+metric("换货",m.changes+" 次")+'</div>'+missing+'</div>';
}
function showCase(){
 const k=$("batch").value;
 selected=DATA.rows[level][k];
 const a=selected.methods[left], b=selected.methods[right];
 changes=a.timeline.filter((e,i)=>change(e,b.timeline[i])).map(e=>e.slot);
 $("summary").innerHTML=brief(left,a)+brief(right,b);
 let s='<b>'+k+'　车额 '+selected.quota+' 辆</b>　';
 if(changes.length)s+=slotLabel(changes[0])+"首次出现不同安排。";
 else s+="两组发车安排相同。";
 if(selected.lower!==null) {
  s+="放宽择时和装货票数限制，发完也至少要 "+selected.lower+" 趟。";
  if(a.full&&b.full){
   const details=shifts(selected),latest=details[0],time=a.mean_s-b.mean_s,peak=b.peak_difference_s-a.peak_difference_s;
   s+=(time===0?"平均等待相同":("每票平均"+(time>0?"少等 ":"多等 ")+delta(Math.abs(time)).slice(1)))+"，全批最长等待"+(peak===0?"不变":"变化 "+delta(peak))+"。";
   if(latest.delay>0){
    s+="<br><b>单票最大延后</b>　第 "+latest.ticket+" 票"+(latest.from===latest.to?"仍在同一班":"从"+slotLabel(latest.from)+"改到"+slotLabel(latest.to))+"，多等 "+stamp(latest.delay)+"。";
    const first=details.at(-1);
    if(first.delay<0)s+="第 "+first.ticket+" 票提前最多，少等 "+stamp(-first.delay)+"。";
   }
  }
  if(!a.full||!b.full)s+="至少一组未发完，不计节车和等待收益。";
 } else {
  const why={SINGLE_TICKET:"单票装载冲突，涉及公开票序 "+selected.blocked.join("、"),NO_SLOT:"个别订单无可用班次",WINDOW_OR_QUOTA:"时限内的装运需求超过可用班次或车额",QUEUE:"即使放宽装载和等货条件，按当前队列限制仍发不完"};
  s+=why[selected.conflict]+"。未发原因单独核算。";
 }
 $("reason").innerHTML=s;
 $("timeline").style.setProperty("--n",a.timeline.length);
 let content='<span></span>'+a.timeline.map(e=>'<span class="axis">'+e.slot+'</span>').join("");
 for(const arm of [left,right]){
  content+='<b>'+arm+'</b>'+selected.methods[arm].timeline.map(e=>{
   const t=arm+" "+slotLabel(e.slot)+" "+kind[e.status]+(e.sent.length?" "+e.sent.length+" 票":"");
   return '<button class="'+(changes.includes(e.slot)?"diff":"")+'" data-s="'+e.status+'" data-i="'+e.slot+'" title="'+t+'" aria-label="'+t+'">'+(e.sent.length||actionText[e.status])+'</button>';
  }).join("");
 }
 $("timeline").innerHTML=content;
 $("timeline").querySelectorAll("button").forEach(btn=>btn.onclick=()=>pickSlot(+btn.dataset.i));
 $("slot").replaceChildren(...a.timeline.map(e=>choice(e.slot,slotLabel(e.slot)+(changes.includes(e.slot)?" · 有变化":""))));
 const first=a.timeline.find(e=>e.sent.length||e.status==="BLOCKED");
 pickSlot(changes[0]??first?.slot??0);
}
function drawing(boxes,upper){
 const z=boxes.filter(p=>upper?p[3]>0:p[3]===0);
 const ttl=upper?"上层":"底层";
 const svg=z.map(p=>{
  const [n,x,y,h,dx,dy,dz]=p;
  const text=dx>=4&&dy>=3?'<text x="'+(x+dx/2)+'" y="'+(y+dy/2)+'" dominant-baseline="central" text-anchor="middle" fill="#112f36" font-size="2.35" font-weight="700" pointer-events="none">'+n+'</text>':"";
  return '<g><title>第 '+n+' 票 · '+dx+' × '+dy+' × '+dz+' · 底高 '+h+'</title><rect x="'+x+'" y="'+y+'" width="'+dx+'" height="'+dy+'" fill="'+colors[(n-1)%colors.length]+'" stroke="#31505a" stroke-width=".14"/>'+text+'</g>';
 }).join("");
 return '<div><h4>'+ttl+' · '+z.length+' 箱</h4><svg viewBox="0 0 60 25" role="img" aria-label="'+ttl+'俯视图，共 '+z.length+' 箱">'+(svg||'<text x="30" y="13" text-anchor="middle" fill="#4f676b" font-size="3.3">空层</text>')+'</svg></div>';
}
function detail(arm,e){
 const why={NO_BOUND:"已齐货没有达到严格超限条件。",INCOMPLETE:"已知货两种走法没能各用两辆车发完。",LATER:"先发会使已知货中至少一票更晚。",QUOTA:"车额不足两辆。",UNKNOWN:"出现未定，沿用原等货动作。",CAP:"推演达到预算，沿用原等货动作。",BASE:"下一班预计能拼入待齐票，等一班。"};
 let status=kind[e.status],info="";
 if(e.status==="SEND"){
  if(e.chosen)info=e.reason==="RESCUE"?"原清单余货下一班难以一次发完。换票后，当前可见货有两车装法。":"两种搭配都能分两车发完。换票让预计总等待缩短，下一车重量、体积和最低占地不增。";
  else if(e.permit.length)info=arm==="R"?"首张外仍有已齐货，按简单规则先走。":"满足已齐货先发条件，按原清单提前走。";
  else if(e.reason==="UNKNOWN"||e.reason==="CAP")info="换货比较遇到未定或达到预算，保留已验合格的首张。";
  else if(e.trials)info="比较同票数装法后保留首张清单。";
  else info="本班按首张合格清单发车。";
 } else if(e.status==="WAIT")info=(why[e.base]||"符合等待资格，按规则等下一班。")+" 预计能拼到 "+e.permit.length+" 票，下班重新选货。";
 else if(e.status==="NO_BUDGET")info="已有齐备票，但原车额已用完。";
 else if(e.status==="BLOCKED")info="没有通过全部限制的可发清单。须结合时间、装载和未定记录排查。";
 else info=e.pending?"已登记货物尚未齐备。":"暂无已登记的待发货物。";
 const chips=e.sent.map(x=>'<span class="ticket">'+x+'</span>').join("");
 let text='<div class="line"><h3>'+tag(arm)+'</h3>'+chip(status+(e.sent.length?" "+e.sent.length+" 票":""),["BLOCKED","NO_BUDGET"].includes(e.status))+'</div>';
 text+='<p class="small">已齐 '+e.ready+' 票　待齐 '+e.pending+' 票　剩余 '+e.budget+' 个车额</p><p class="explain">'+info+'</p>';
 if(e.chosen)text+='<p class="note">原清单 '+e.first.join("、")+'。下一车预计带 '+e.left.join("、")+'。仅执行本车。</p>';
 if(e.sent.length)text+='<div><span class="small">实发票序　</span>'+chips+'</div><p class="note">'+e.boxes+' 箱　底面占用 '+(100*e.floor/1500).toFixed(1)+'%　载重利用 '+(100*e.mass/1259500).toFixed(1)+'%</p><div class="plan">'+drawing(e.layout,false)+drawing(e.layout,true)+'</div>';
 return '<div class="compare vertical">'+text+'</div>';
}
function pickSlot(i){
 at=i;
 $("slot").value=String(i);
 $("currentSlot").textContent=slotLabel(at)+(changes.includes(at)?"　两组安排不同":"　两组安排相同");
 $("timeline").querySelectorAll("button").forEach(btn=>{const on=+btn.dataset.i===i;btn.classList.toggle("current",on);btn.setAttribute("aria-pressed",String(on))});
 const container=$("track"),current=$("timeline").querySelector(".current");
 container.scrollLeft+=current.getBoundingClientRect().left-container.getBoundingClientRect().left-container.clientWidth/2+current.clientWidth/2;
 $("plans").innerHTML=[left,right].map(a=>detail(a,selected.methods[a].timeline[i])).join("");
}
function example(wave){
 $("wave").setAttribute("aria-pressed",String(wave));
 $("quiet").setAttribute("aria-pressed",String(!wave));
 const q=DATA.examples[wave?"pair_wave":"pair_quiet"];
 $("outcomes").innerHTML=["G1","G2"].map(a=>{
  const r=q[a];
  return '<div class="card"><div class="line"><strong>'+label(a)+'</strong><span>'+r.loads.length+' 趟 · '+(r.left.length?r.left.length+' 票未发':'全部发完')+'</span></div><div class="route">'+r.loads.map(g=>'<span>装 '+g.join("、")+' 号</span>').join(" → ")+(r.left.length?'<span class="leftover">剩 '+r.left.join("、")+' 号</span>':"")+'</div></div>';
 }).join("");
 $("insight").textContent=wave?"两票新货各重 7500。2 号重 6000，无法和任一新货合车。原来分开的 3、4 号却能各配一票新货。用完 3 个车额，换货组仍有第 6 票未发。":"没有新货时，换货组用两车发完，少用一车。切换后续到货，观察第一步相同的决定如何改变整批结果。";
}
$("quiet").onclick=()=>example(false);
$("wave").onclick=()=>example(true);
$("pair").onchange=()=>{$("scope").value="all";doLevel()};
$("stratum").onchange=()=>{level=$("stratum").value;$("scope").value="all";doLevel()};
$("scope").onchange=doLevel;
$("batch").onchange=showCase;
$("slot").onchange=()=>pickSlot(+$("slot").value);
for(const [id,d] of [["prev",-1],["next",1]])$(id).onclick=()=>{
 $("batch").selectedIndex=($("batch").selectedIndex+d+list.length)%list.length;
 showCase()
};
example(false);
const jump=(n,k,p)=>{
 level=n;
 $("pair").value=p;
 $("scope").value="all";
 doLevel();
 $("batch").value=k;
 showCase();
};
for(const [n,k,p,s] of [["100","478A","E1_E2","478A　补发最后一票"],["100","389B","E1_E2","389B　少发一车"],["10","444A","E1_E2","444A　一票晚走四小时"],["10","381A","G1_E1","381A　提前发车"],["10","366A","G1_E1","366A　单票装不下"]]){
 if(!DATA.rows[n]?.[k])continue;
 const button=document.createElement("button");
 button.textContent=s;
 button.type="button";
 button.onclick=()=>{jump(n,k,p);$("cases").scrollIntoView({block:"start"})};
 $("shortcuts").append(button);
}
if(DATA.rows["100"]?.["478A"])jump("100","478A","E1_E2");
else
doLevel();
