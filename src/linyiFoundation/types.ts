// Distributable training input only. Seconds, mm, g, fen. Never a dispatch instruction.
export type XY = [number, number]
export type Pos = [number, number, number]
export type ScenarioCode = 'NORMAL' | 'MAINT' | 'HOLD' | 'TRUCK' | 'ARRIVE' | 'SAFETY' | 'ROAD' | 'AGE' | 'BILL'
export type Variation = {
  id: ScenarioCode
  label: string
  hold?: string
  absent?: string
  lateTruck?: string
  lateBy?: number
  shutdown?: XY
  safety?: string
  delayTrip?: string
  extraTransit?: number
  carryOrder?: string
  carrySeconds?: number
  billTrip?: string
  billFreight?: number
  billQuote?: number
  billReported?: number
}
export type Order = {
  id: string; scan: number; pieces: number; net: number; stop: string; trip: string; freightFen: null
}
export type Lot = {
  id: string; order: string; trip: number; at: number; pieces: number; net: number; gross: number
  article: Pos; tiers: number; envelope: Pos; full: boolean; review: boolean; slot: XY
  rank: number; place: Pos; handling: 'DRY_BOX_SIM'; physicalVerified: false
}
export type Trip = {
  id: string; lane: string; stop: string; city: string; bay: number; source: 'contract' | 'spot'
  call: number; confirm: number; gate: number; vehicle: string; truck: string
  box: Pos; door: XY; payload: number; cube: number; drive: number; appointment: number; deadline: number
  quoteFen: null; reportedFen: null; feeEvidence: 'UNKNOWN'; units: number[]
}
export type Geometry = {
  outer: XY; main: XY; dock: XY; shuttle: XY; slot: XY; slotY: number[]; slotPitch: number; slotLimit: number
  deck: number; cartLift: number; conveyor: number; forkLift: number; pack: XY; feed: XY; wrap: XY
  handoff: XY; forkReach: number; homeY: number; receipt: XY; preSort: XY; prePitch: number
  yardLimit: number; sortLimit: number; cartHome: XY[]; pallet: Pos; headGap: number; rowGap: number
  offset: number; gateY: number; queueLimit: number; queuePitch: number; desk: XY; filmPost: XY
  supplyPost: XY; walkX: number; sparePallets: number; feeder: XY; feederPitch: XY
  feederLanes: number; feederDepth: number; quarantine: XY; inboundY: number; waitingY: number
  insertClearance: number; apron: number; transferHeight: number
}
export type Shift = {
  version: string; timezone: string; epoch: string; seed: number; source: 'SYNTHETIC_TRAINING'
  production: false; realRelease: false; optimization: false
  network: {id: string; label: string; candidate_stops: {id: string; label: string}[]}[]
  orders: Order[]; lots: Lot[]; trips: Trip[]; geom: Geometry; provenance: Record<string, string>
  rules: {timeout: number; penaltyFen: null; marginFen: number; split: false; crossLane: false
    manualOverride: false; authority: 'SIMULATION_ONLY'; maxPalletG: number; maxPalletMm: number; excluded: string[]}
  sec: {
    inspect: number; inspectPiece: number; recheck: number; emptyLot: number; supply: number
    buildBase: number; buildPiece: number; film: number; gateCheck: number; back: number
    prepare: number; secure: number; leave: number; unload: number; receipt: number
    unloadSetup: number; receivingWait: number[]
  }
  speed: Record<'belt' | 'feed' | 'agvLoaded' | 'agvEmpty' | 'forkLoaded' | 'forkEmpty' |
    'forkDoor' | 'shift' | 'roller' | 'walk' | 'forkInsert', number>
  cases: Variation[]
}
export type Block = [number, number, number, number, number, number, number, string]
export type Operation = [subject: string, step: string, start: number, end: number, devices: string, slot: number, trip: number, ref: string]
export type Leg = [subject: string, start: number, end: number, x: number, y: number, z: number,
  east: number, south: number, high: number, phase: string, link: string]
export type Hold = [device: string, actor: string, start: number, end: number]
export type Wait = [actor: string, action: string, start: number, end: number, reason: string]
export type Mark = [moment: number, actor: string, mark: string, trip: number]
export type Balance = [at: number, supply: number, action: string, unit: string, reserve: number]
export type Receipt = [id: string, trip: number, scan: number, depart: number, sign: number, due: number, over: boolean, late: number | null, state: string]
export type Journey = [id: string, gate: number, ready: number, bay: number, depart: number, arrival: number, sign: number, loaded: number, step: string, diff: number | null, reported: number | null, authorized: false]
export type Result = {
  id: ScenarioCode; ops: Operation[]; legs: Leg[]; holds: Hold[]; waits: Wait[]; events: Mark[]
  stock: Balance[]; tickets: Receipt[]; trips: Journey[]; ends: number; cut: number; release: false
}
export type Proof = {fingerprint: string; model: string; audit: string; digests: Record<ScenarioCode,string>; librarySeconds: number}
