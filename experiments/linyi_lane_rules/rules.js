/* Small local operator walkthrough. Geometry comes from checked, homogeneous templates. */
function createDesk(config, fixtures) {
  const g=config.gate, w=config.warehouse, lanes=config.lanes;
  const s={now:16*3600, seq:0, booking:0, queues:{}, trucks:[], logs:[], waves:[], mode:'manual'};
  const time=t=>'第'+(1+Math.floor(t/86400))+'天 '+[Math.floor(t/3600)%24,Math.floor(t/60)%60,t%60].map(n=>String(n).padStart(2,'0')).join(':');
  const note=(q,msg)=>s.logs.unshift({time:time(s.now),group:q.key,description:msg});
  function queue(line,stop,owner,kind) {
    if (!lanes[line]?.stops[stop] || !['甲','乙'].includes(owner) || !fixtures.goods[kind]) throw Error('未知队列');
    const key=[lanes[line].stops[stop].id,owner,kind].join('/');
    return s.queues[key]??={key,line,stop,owner,kind,ready:[],pending:[],sent:[],fee:480};
  }
  const active=q=>s.trucks.find(t=>t.key===q.key && ['预约','到仓'].includes(t.state));
  const trucks=q=>s.trucks.filter(t=>t.key===q.key && !['离场','撤约'].includes(t.state));
  const groups=()=>Object.values(s.queues).filter(q=>q.ready.length+q.pending.length+trucks(q).length);
  function add(q,n,complete=true) {
    if(!Number.isInteger(n)||n<1||n>52) throw Error('每次输入 1 至 52 票');
    for(let i=0;i<n;i++) (complete?q.ready:q.pending).push({id:++s.seq,scan:s.now,ready:complete?s.now:null,fee:q.fee});
    note(q,(complete?'扫码齐货 ':'已扫待齐 ')+n+' 票');
  }
  function ready(q) {
    if(!q.pending.length) throw Error('没有待齐货');
    const n=q.pending.length;
    for(const o of q.pending.splice(0)) q.ready.push({...o,ready:s.now});
    q.ready.sort((a,b)=>a.scan-b.scan||a.id-b.id);
    note(q,'补齐 '+n+' 票，保留原扫描时间');
  }
  function income(q,fee) {
    if(active(q)) throw Error('已预约，不再修改该批收入');
    if(!Number.isSafeInteger(fee)||fee<0||fee>100000) throw Error('每票限 0 至 100000 个整数元');
    q.fee=fee;
    for(const o of [...q.ready,...q.pending]) o.fee=fee;
    note(q,'本队列未预约票模拟收入设为每票 '+fee+' 元');
  }
  function capacity() {
    const h=(s.now/3600)%24, team=h>=w.dayFrom&&h<w.nightFrom?w.dayTeams:w.nightTeams;
    const busy=s.trucks.filter(t=>['装车','封车'].includes(t.state));
    const free=Array.from({length:w.docks},(_,n)=>n+1).filter(i=>!busy.some(t=>t.dock===i));
    const loading=busy.filter(t=>t.state==='装车').length;
    return {team,busy,free,loading,slots:w.transferSlots-busy.reduce((a,t)=>a+t.slots,0)};
  }
  function evaluate(q,i) {
    const t=active(q), booked=t?t.reserved:[], candidates=[...booked,...q.ready];
    const item=fixtures.goods[q.kind], vehicle=fixtures.trucks[i], approved=fixtures.plans[q.kind][i];
    const lead=t?Math.max(0,t.eta-s.now):g.leadMin*60;
    let n=Math.min(candidates.length,approved.length-1);
    // A late addition must never turn an on-time reserved trip into a late one.
    // Keep the stored booking intact. Any excluded tickets remain in their queue.
    const floor=t?booked.length:1;
    const tooLate=count=>candidates.slice(0,count).some(o=>
      s.now+lead+w.firstSec+w.unitSec*count*item.units+w.sealSec>o.scan+g.deadlineH*3600);
    while(n>floor && tooLate(n)) n--;
    const selected=candidates.slice(0,n);
    const first=n?Math.min(...selected.map(o=>o.scan)):null;
    const units=n*item.units, kg=units*item.kg, m3=units*item.size.reduce((v,k)=>v*k,1)/1e9;
    const quote=lanes[q.line].quotes[i];
    const wait=t?Math.max(0,s.now-t.eta):0;
    const waitFee=Math.round(Math.max(0,wait-g.freeWaitMin*60)*g.waitHourly*100/3600)/100;
    const age=first===null?0:s.now-first;
    const ageReady=n?s.now-Math.min(...selected.map(o=>o.ready)):0;
    const fill=Math.max(kg/vehicle.max_kg,m3/vehicle.max_m3);
    const margin=selected.reduce((v,o)=>v+o.fee,0)-quote-waitFee;
    const aged=n>0 && ageReady+lead>=g.ageHours*3600;
    const econ=fill>=g.minRatio && margin>=g.minMargin;
    const near=q.ready.length>=g.nearCount || q.ready.length*item.units>=g.nearUnits ||
      q.ready.some(o=>s.now-o.ready>=g.nearH*3600);
    const trigger=n>=g.minCount||units>=g.minUnits||fill>=g.fill||ageReady>=g.dwellH*3600;
    const work=w.firstSec+w.unitSec*units;
    const risk=n>0 && age+lead+work+w.sealSec>g.deadlineH*3600;
    const reason=!n?'无齐货':t&&i!==t.i?'已订其他车':risk?'预计逾时，转人工':
      !aged&&!econ?'等货或等票龄':!t&&!near?'未到预约时点':t&&t.state==='预约'?'车辆在途':
      t&&!trigger?'未达开装条件':aged?'票龄放行':'经营放行';
    return {i,n,selected,first,units,kg,m3,quote,margin,waitFee,fill,work,risk,aged,econ,trigger,near,reason,
      canBook:!t&&!!n&&!risk&&near&&(aged||econ),
      canStart:t?.state==='到仓'&&i===t.i&&n>0&&n>=booked.length&&!risk&&trigger&&(aged||econ),
      layout:approved[n]};
  }
  function options(q) {
    const byTruck=fixtures.trucks.map((_,i)=>evaluate(q,i));
    const best=byTruck.filter(v=>v.canBook).sort((a,b)=>b.n-a.n||a.quote-b.quote||a.i-b.i)[0];
    return {byTruck,best};
  }
  function book(q,i) {
    const offer=evaluate(q,i);
    if(!offer.canBook) throw Error(active(q)?'本组已有预约，请先复核或撤约':offer.reason);
    const t={id:++s.booking,key:q.key,state:'预约',i,called:s.now,eta:s.now+60*g.leadMin,
      reserved:q.ready.splice(0,offer.n),quote:offer.quote};
    s.trucks.push(t);
    note(q,'约车 #'+t.id+'，'+config.trucks[i]+'，预留 '+t.reserved.length+' 票。'+offer.reason);
  }
  function cancel(q) {
    const t=active(q);
    if(!t) throw Error('没有可撤销的预约');
    t.waitFee=evaluate(q,t.i).waitFee;
    const n=t.reserved.length;
    q.ready.push(...t.reserved.splice(0));
    q.ready.sort((a,b)=>a.scan-b.scan||a.id-b.id);
    t.state='撤约'; t.cancelled=s.now;
    note(q,'撤约 #'+t.id+'，释放 '+n+' 票。等待费 '+t.waitFee+' 元，撤约费待核');
  }
  // Non-preemptive work. Check the crew cap both now and when day shift ends.
  function blocked(offer,c) {
    if(!c.free.length) return '四个月台均被占用';
    if(c.loading>=c.team) return '本班没有空闲班组';
    if(2*(c.loading+1)>w.forklifts) return '缺少配套叉车';
    if(c.slots<Math.min(offer.units,w.perTrip))return '周转位不足';
    const boundary=Math.floor(s.now/86400)*86400+w.nightFrom*3600;
    if(s.now<boundary && s.now+offer.work>boundary &&
       c.busy.filter(t=>t.state==='装车' && t.end>boundary).length>=w.nightTeams)
      return '跨班后夜班班组不足';
    return '';
  }
  function priority() {
    const c=capacity();
    return s.trucks.filter(t=>t.state==='到仓')
      .map(t=>({t, offer:evaluate(s.queues[t.key],t.i)})).filter(row=>row.offer.canStart && !blocked(row.offer,c))
      .sort((a,b)=>a.offer.first-b.offer.first || a.t.id-b.t.id).map(row=>row.t);
  }
  function status(q) {
    const t=active(q);if(!t) return '请先预约';
    const offer=evaluate(q,t.i);
    if(!offer.canStart) return offer.reason;
    const c=capacity();
    const issue=blocked(offer,c);
    if(issue)return issue;
    const first=priority()[0];
    if(first!==t) return '先处理 #'+first.id+' · '+first.key;
    return '可开装';
  }
  function start(q,checked) {
    if(!checked)throw Error('请先核车、核货、核许可');
    const why=status(q);if(why!=='可开装')throw Error(why);
    const t=active(q),v=evaluate(q,t.i);
    const extra=v.n-t.reserved.length;
    t.loaded=[...t.reserved.splice(0),...q.ready.splice(0,extra)];
    Object.assign(t,{dock:capacity().free[0],start:s.now,slots:Math.min(v.units,w.perTrip),
      end:s.now+v.work,depart:s.now+v.work+w.sealSec,margin:v.margin,waitFee:v.waitFee,
      state:'装车',reason:v.reason});
    note(q,'#'+t.id+' 在 '+t.dock+' 号台开装，补入 '+extra+' 票，锁定 '+v.n+' 票，'+v.reason);
  }
  // One synthetic operating day. Each hour closes before its receipts are visible.
  function openDay() {
    if(s.seq || s.mode!=='manual') throw Error('请在空白演练中初始化');
    s.mode='day';
    s.now=0;
    lanes.forEach((lane,line)=>{
      if(!lane.hours) {
        s.waves.push({at:16*3600,line,n:config.day.exampleCounts[lane.id]});
        return;
      }
      let cumulative=0,prior=0;
      lane.hours.forEach((count,h)=>{
        cumulative+=count;
        const total=Math.round(cumulative/config.day.days);
        if(total>prior)s.waves.push({at:(h+1)*3600,line,n:total-prior});
        prior=total;
      });
    });
    s.waves.sort((a,b)=>a.at-b.at || a.line-b.line);
    advance(16*3600);
  }
  function advance(seconds) {
    if(!Number.isInteger(seconds)||seconds<1||seconds>172800)throw Error('无效时间');
    const until=s.now+seconds;
    const due=t=>({'预约':t.eta,'装车':t.end,'封车':t.depart})[t.state]??Infinity;
    for(;;){
      const t=s.trucks.filter(t=>due(t)<=until).sort((a,b)=>due(a)-due(b)||a.id-b.id)[0];
      const wave=s.waves[0];
      if(wave && wave.at<=until && (!t || wave.at<=due(t))) {
        s.now=wave.at;
        s.waves.shift();
        add(queue(wave.line,0,'甲',0),wave.n);
        continue;
      }
      if(!t)break;
      s.now=due(t);
      const q=s.queues[t.key];
      if(t.state==='预约') {t.state='到仓';note(q,'#'+t.id+' 到仓，等待复核');}
      else if(t.state==='装车') {t.state='封车';note(q,'#'+t.id+' 已装完，归还班组和叉车，月台继续占用');}
      else {t.state='离场';q.sent.push(...t.loaded);note(q,'#'+t.id+' 发出 '+t.loaded.length+' 票，释放月台和周转位');}
    }
    s.now=until;
  }
  function audit(){
    const ids=new Set();
    for(const q of Object.values(s.queues)){
      const tickets=[...q.pending,...q.ready,...q.sent,...trucks(q).flatMap(t=>t.loaded??t.reserved)];
      for(const o of tickets){if(ids.has(o.id))throw Error('重复占票');ids.add(o.id)}
    }
    const c=capacity();
    if(ids.size!==s.seq||new Set(c.busy.map(t=>t.dock)).size!==c.busy.length||c.slots<0||
       c.loading>c.team || c.loading*2>w.forklifts || c.busy.length>w.docks)
      throw Error('票数或资源不守恒');
    return ids.size;
  }
  return {s,queue,time,active,trucks,groups,add,ready,income,capacity,evaluate,options,book,cancel,priority,status,start,openDay,advance,audit};
}
