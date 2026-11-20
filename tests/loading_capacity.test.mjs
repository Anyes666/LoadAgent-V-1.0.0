import test from 'node:test';
import assert from 'node:assert/strict';
import {loadingCapacity} from '../src/loadingCapacity.ts';

test('older offline data uses the minimum of declared and geometric capacity',()=>{
 assert.deepEqual(loadingCapacity({max_volume:30.1,inner_m:[6,2.5,2]}),{declared:30.1,geometry:30,effective:30});
 assert.deepEqual(loadingCapacity({max_volume:20,inner_m:[6,2.5,2]}),{declared:20,geometry:30,effective:20});
});

test('missing dimensions remain unknown',()=>{
 assert.deepEqual(loadingCapacity(undefined),{declared:null,geometry:null,effective:null});
 assert.equal(loadingCapacity({max_volume:20,inner_m:null}).effective,null);
 assert.equal(loadingCapacity({max_volume:20,inner_m:[6,-2,2]}).geometry,null);
});
