import test from 'node:test';
import assert from 'node:assert/strict';
import {loadTS} from './asset_loader.mjs';
const {PlaybackClock}=await import(await loadTS(new URL('../src/centre3d/playbackClock.ts',import.meta.url)));
const {inferredProfile}=await import(await loadTS(new URL('../src/assets3d/replayPackaging.ts',import.meta.url)));
test('sampling cadence does not affect archived time across skipped events, pause, speed changes or visibility',()=>{
  const clock=new PlaybackClock();clock.seek(1000,0);clock.configure(true,1800,1e6,0);
  assert.equal(clock.sample(100),1180);assert.equal(clock.sample(1000),2800);
  clock.configure(true,1,1e6,1000);assert.equal(clock.sample(2000),2801);
  clock.visibility(true,2000);assert.equal(clock.sample(86000),2801);
  clock.visibility(false,86000);assert.equal(clock.sample(87000),2802);
  clock.configure(false,1,1e6,87000);clock.seek(1050,90000);assert.equal(clock.sample(95000),1050);
  clock.configure(true,5,1052,95000);assert.equal(clock.sample(96000),1052);
});
test('visual packaging is stable for the same dimensions across policies and rotation',()=>{
  for(const [size,kind] of [[[.65,.55,.55],'parcel'],[[1,1.2,.9],'standard-pallet'],[[.8,1,1],'cage-pallet'],[[1,1.2,1.2],'wrapped-pallet']]){
    assert.equal(inferredProfile(size).kind,kind); assert.equal(inferredProfile([size[1],size[0],size[2]]).kind,kind);
  }
  assert.equal(inferredProfile([0,1,1]),undefined);
});

