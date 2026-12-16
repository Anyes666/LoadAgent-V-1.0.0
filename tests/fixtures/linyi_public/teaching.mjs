import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fixtures } from '../../../experiments/linyi_demo/build.mjs'
import { reference } from '../../../experiments/linyi_warehouse/teaching.mjs'
import { root } from '../../../experiments/linyi_warehouse/teaching-source.mjs'

// A requested or partially present run must pass the historical checks.
// The portable fixture supplies a teaching scene, never a substitute PLE ledger.
export function teachingFixture() {
  const frozen = JSON.parse(readFileSync(join(root,'experiments/linyi_warehouse/release_inputs.json'),'utf8'))
  const requested = process.env.LY_TEACHING_AUDIT
  const fromArchive = requested !== undefined || existsSync(join(root, 'artifacts/linyi_warehouse', frozen.native))
  return {fromArchive, data:fromArchive ? reference(requested ?? frozen.native) : fixtures()}
}
