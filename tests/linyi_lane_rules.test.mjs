// Run with node --test tests/linyi_lane_rules.test.mjs. Uses the local walkthrough only.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {runInNewContext} from 'node:vm';

const root = process.env.LOADAGENT_WALKTHROUGH || fileURLToPath(new URL('./fixtures/linyi_lane_rules/', import.meta.url));
const local = name => JSON.parse(readFileSync(join(root, name), 'utf8'));
const source = new URL('../experiments/linyi_lane_rules/rules.js', import.meta.url);
const createDesk = runInNewContext(readFileSync(source, 'utf8') + '\ncreateDesk');
const config = local('28线规则.json'), fixtures = local('演练装车样例.json');
const desk=()=>createDesk(config,fixtures);
const group=(d,i=3)=>d.queue(i,0,'甲',0);
function request(d,q,amount=30) {
  d.income(q,2000);d.add(q,amount);const v=d.options(q).best;
  d.book(q,v.i);return d.active(q);
}

test('28 方向与 46 个交接标签都可独立预约，票数守恒',()=>{
  assert.equal(config.lanes.length,28);
  assert.equal(new Set(config.lanes.map(l=>l.id)).size,28);
  assert.equal(config.lanes.flatMap(l=>l.stops).length,46);
  assert.equal(config.warehouse.docks,4);
  const d=desk();
  for(const [i,l] of config.lanes.entries()) for(const [j] of l.stops.entries()){
    const q=d.queue(i,j,'甲',0);
    request(d,q);
    assert.equal(d.active(q).reserved.length,30);
  }
  assert.equal(d.groups().length,46);assert.equal(d.audit(),1380);
});
test('同线不同站、同站不同货主、未齐票互不补配',()=>{
  const d=desk(),a=group(d,4),b=d.queue(4,1,'甲',0),c=d.queue(4,0,'乙',0);
  d.add(b,6);d.add(c,12);d.add(a,1,false);request(d,a);
  assert.equal(a.pending.length,1);assert.equal(d.active(a).reserved.length,30);
  assert.equal(d.options(b).best,undefined);assert.equal(d.options(c).best,undefined);
  assert.equal(d.audit(),49);
});
test('预约排他、到仓复核、补一票、冻结后留下一车、封车释放',()=>{
  const d=desk(),q=group(d);d.add(q,30);
  const v=d.options(q).best;assert.equal(v.i,1);d.book(q,v.i);
  assert.throws(()=>d.book(q,v.i));assert.throws(()=>d.start(q,true));
  d.add(q,1);d.advance(1800);assert.throws(()=>d.start(q,false));
  d.start(q,true);const t=d.trucks(q)[0];
  assert.equal(t.loaded.length,31);d.add(q,1);assert.equal(t.loaded.length,31);
  d.advance(960);assert.equal(t.state,'封车');assert.equal(d.capacity().free.length,3);
  d.advance(600);assert.equal(t.state,'离场');assert.equal(q.sent.length,31);
  assert.equal(d.capacity().free.length,4);assert.equal(d.audit(),32);
});
test('撤约仅释放一次、原票龄及已发生等待费保留',()=>{
  const d=desk(),q=group(d);const t=request(d,q);d.advance(7200);d.cancel(q);
  assert.equal(t.waitFee,120);assert.throws(()=>d.cancel(q));
  assert.equal(q.ready.length,30);assert.equal(q.ready[0].scan,d.s.now-7200);d.audit();
});
test('日班第五辆排队，封车时仍占用月台',()=>{
  const d=desk(),qs=[0,1,2,3,4].map(i=>group(d,i));
  qs.forEach(q=>request(d,q));d.advance(1800);
  assert.throws(()=>d.start(qs[1],true));
  qs.slice(0,4).forEach(q=>d.start(q,true));
  assert.equal(d.capacity().free.length,0);assert.throws(()=>d.start(qs[4],true));
  d.advance(930);assert.equal(d.capacity().loading,0);assert.throws(()=>d.start(qs[4],true));
  d.advance(600);d.start(qs[4],true);assert.equal(d.capacity().free.length,3);d.audit();
});
test('跨班车提前占用夜班名额，第三车在白班结束前就被拦截',()=>{
  const d=desk();d.advance(2*3600+25*60);
  const qs=[0,1,2,3].map(i=>group(d,i));qs.forEach(q=>request(d,q));d.advance(1800);
  qs.slice(0,2).forEach(q=>d.start(q,true));
  assert.throws(()=>d.start(qs[2],true),/跨班/);d.advance(300);
  assert.equal(d.capacity().loading,2);assert.equal(d.capacity().team,2);
  assert.throws(()=>d.start(qs[3],true));d.advance(630);d.start(qs[2],true);d.audit();
});
test('恰好 19 时装完的四辆车可转封车，不占用夜班班组',()=>{
  const d=desk();d.advance(3*3600-1800-930);
  const qs=[0,1,2,3].map(i=>group(d,i));qs.forEach(q=>request(d,q));d.advance(1800);
  qs.forEach(q=>d.start(q,true));d.advance(930);
  assert.equal(d.capacity().loading,0);assert.equal(d.capacity().free.length,0);d.audit();
});
test('最老票已等 47 小时 15 分，12 票保留最大可按时离场的 9 票',()=>{
  const d=desk(),q=group(d);d.add(q,12);
  d.advance(47*3600+15*60);
  const v=d.options(q).best;assert.equal(v.n,9);
  d.book(q,v.i);d.advance(1800);d.start(q,true);d.advance(900);
  assert.equal(q.sent.length,9);assert.equal(q.ready.length,3);
  assert.equal(d.evaluate(q,0).risk,true);d.audit();
});
test('28 线同步收货按小时才开放可用票，首日封顶，早晚两种推进方式一致',()=>{
  const d=desk();d.openDay();
  assert.equal(d.groups().length,28);assert.throws(()=>d.openDay());
  assert.equal(group(d,5).ready.length,69);assert.equal(group(d,11).ready.length,5);
  assert.equal(group(d,27).ready.length,3);
  assert.ok(d.options(group(d,5)).best);assert.equal(d.options(group(d,11)).best,undefined);
  const x=desk();x.openDay();
  const n=d.audit();assert.equal(n,875);d.advance(3599);assert.equal(d.audit(),n);
  d.advance(1);assert.equal(d.audit(),1083);d.advance(7*3600);
  x.advance(8*3600);assert.equal(d.audit(),1552);assert.equal(x.audit(),d.audit());
  assert.equal(d.s.waves.length,0);
  for(const [i,l] of config.lanes.entries()){
    assert.equal(group(d,i).ready.length,l.hours?Math.round(l.july/21):config.day.exampleCounts[l.id]);
    assert.deepEqual(group(x,i).ready,group(d,i).ready);
  }
  d.advance(86400);assert.equal(x.audit(),d.audit());
});
test('旧扫描晚齐货，其他票的 20 小时不会重置',()=>{
  const d=desk(),q=group(d);
  d.add(q,1,false);d.advance(60);d.add(q,2);d.advance(72000);d.ready(q);
  assert.ok(d.options(q).best.aged);d.audit();
});
test('到仓后补入更早扫描的票，按实际候选最早时刻排队',()=>{
  const d=desk(),a=group(d),b=group(d,0);
  d.add(b,1,false);d.advance(10);request(d,a);d.advance(10);request(d,b);
  d.advance(1800);d.ready(b);
  assert.equal(d.priority()[0].key,b.key);
});
test('48 小时恰好离场允许，晚一秒拦截，补入新票不得拖迟原预约',()=>{
  for(const extra of [0,1]){
    const d=desk(),q=group(d);d.add(q,1);
    d.advance(172800-1800-660+extra);
    const offer=d.options(q).best;
    if(extra){assert.equal(offer,undefined);continue;}
    d.book(q,offer.i);d.advance(1800);d.add(q,1);
    d.start(q,true);d.advance(660);
    assert.equal(q.sent.length,1);assert.equal(q.ready.length,1);d.audit();
  }
});
test('279 个固定布局均整票、无重复单元，易碎禁压不能上叠',()=>{
  let total=0;
  for(const [i,row]of fixtures.plans.entries())for(const [j,col]of row.entries())
    for(let n=1;n<col.length;n++){
      const items=col[n].order;
      assert.equal(items.length,n*fixtures.goods[i].units);
      assert.equal(new Set(items.map(p=>p[0])).size,items.length);
      assert.ok(items.length*fixtures.goods[i].kg<=fixtures.trucks[j].max_kg);
      if(i===1)assert.ok(items.every(item=>item[3]===0));
      total++;
    }
  assert.equal(total,279);
});
