import test from 'node:test';
import assert from 'node:assert/strict';
import config from '../vite.config.ts';

test('dependency scanning starts at the application entry',()=>{
 assert.deepEqual(config.optimizeDeps.entries,['index.html']);
});

test('runtime and evidence trees are excluded from recursive file watching',()=>{
 for(const directory of ['artifacts','acceptance','runtime','exports','v2-native','.Codex']){
  assert.ok(config.server.watch.ignored.includes(`**/${directory}/**`));
 }
 assert.equal(config.server.watch.ignored.includes('**/src/**'),false);
 assert.ok(config.server.fs.deny.includes('**/runtime/**'));
});
