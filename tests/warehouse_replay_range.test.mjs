import test from 'node:test';
import assert from 'node:assert/strict';
import {loadTS} from './asset_loader.mjs';

const {tripReplayWindows,tripReplayPhase,replayRange,replayDayAt,replayDays}=await import(await loadTS(new URL('../src/warehouseReplayRange.ts',import.meta.url)));
const first=Date.parse('2025-07-09T00:00:00+08:00')/1000, day=86400;

test('Shanghai midnight starts the next event day, while the archive endpoint belongs to the final day',()=>{
  const run={start:first,end:first+3*day};
  const days=replayDays(run);
  assert.deepEqual(days,[first,first+day,first+2*day]);
  assert.equal(replayDayAt(run,first+day),days[1]);
  assert.equal(replayDayAt(run,run.end),days[2]);
  for(const time of [first,first+day-.25,first+day,first+2*day,run.end]){
    const eligible=days.filter(d=>{const r=replayRange(run,d);return r.start<=time&&time<=r.end});
    assert.deepEqual(eligible,[replayDayAt(run,time)]);
  }
});

test('daily sliders span 24 hours and playback stays inside the recorded portion of partial days',()=>{
  const run={start:first+3600,end:first+day+7200};
  const a=replayRange(run,first),b=replayRange(run,first+day);
  assert.equal(a.axisEnd-a.axisStart,day);
  assert.equal(b.axisEnd-b.axisStart,day);
  assert.equal(a.start,run.start);
  assert.ok(a.end<first+day);
  assert.equal(b.end,run.end);
  assert.deepEqual(replayRange(run,null),{axisStart:run.start,axisEnd:run.end,...run});
});

test('a cross-midnight trip retains its full entry-to-exit window on either day',()=>{
  const midnight=first+day;
  const run={start:first,end:midnight+day};
  const crossing={id:'crossing',arrival:midnight-400,load_start:midnight-120,loaded_at:midnight+60,departure:midnight+660};
  const short={id:'short',arrival:first+90,load_start:first+100,loaded_at:first+103,departure:first+106};
  const pending={id:'pending',arrival:first+500};
  const vehicles=[crossing,pending,short];
  const crossingWindow={trip:crossing,start:crossing.arrival,end:crossing.departure+18,dockEntry:crossing.arrival};
  assert.deepEqual(tripReplayWindows(vehicles,run,replayRange(run,first)),[
    {trip:short,start:short.arrival,end:short.departure+18,dockEntry:short.arrival},
    crossingWindow,
  ]);
  assert.deepEqual(tripReplayWindows(vehicles,run,replayRange(run,midnight)),[crossingWindow]);
  assert.equal(tripReplayPhase(crossingWindow,crossing.loaded_at),'装毕待发');
  assert.equal(tripReplayPhase(crossingWindow,crossing.departure),'驶离中');
  assert.equal(tripReplayPhase(crossingWindow,crossingWindow.end),'已驶离');
});

test('departure at the archive end retains the visual exit, while an unshipped trip ends within the archive',()=>{
  const run={start:0,end:500};
  const departed={id:'departed',arrival:50,load_start:100,loaded_at:300,departure:500};
  const pending={id:'pending',arrival:10,load_start:20,loaded_at:200};
  const [pendingWindow,departedWindow]=tripReplayWindows([pending,departed],run,run);
  assert.equal(pendingWindow.end,200);
  assert.equal(tripReplayPhase(pendingWindow,pendingWindow.end),'装毕待发');
  assert.equal(departedWindow.end,518);
});
