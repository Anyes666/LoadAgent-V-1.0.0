import {Group} from 'three'
import {article, spreader} from './articles'
import {platform} from './deck'
import {runnerPads, type Layout, type Pose} from './motion'
import {group, metal as m, Parts, signs} from './parts'

function supports(parts: Parts, root: Group, p: Layout) {
  const {length:L, width:W, rest, sourceX, sourceZ} = p
  const stops: Group[] = []
  const receiver = group(root,0,0,p.move)
  receiver.name = 'receiver'
  const waiting = group(receiver), received = group(receiver)
  for (const s of signs) {
    // Hold the outer runners, leaving the two fork pockets and wheel path open.
    for (const stage of ['feed','assembly','receiver']) {
      const feed = stage === 'feed', landing = stage === 'receiver'
      const stand = group(landing ? receiver : root,(feed ? sourceX : 0)+s*L*.44,0,feed ? sourceZ : 0)
      stand.name = stage+'-stand'
      parts.box(stand,landing ? m.painted : m.frame,0,rest-.051,0,.082*L,.07,W)
      for (const [a,b] of runnerPads) {
        parts.box(stand,m.rubber,0,rest-.008,(a+b)*W/2,.082*L,.016,(b-a)*W)
      }
      for (const a of signs) {
        parts.box(stand,m.dark,0,(rest-.086)/2,a*.37*W,.075*L,rest-.086,.124)
        parts.box(stand,m.zinc,0,.012,a*.37*W,.1*L,.024,.215)
        parts.box(stand,m.yellow,0,rest-.045,a*(.5*W+.003),.052*L,.039,.006)
      }
    }
    // The side beacons sit clear of the swept carrier and both channels.
    const x = s*(L/2+.08)
    for (const a of signs) {
      const z = W*a*.415
      parts.box(receiver,m.frame,x,(rest+.06)/2,z,.088,rest+.06,.078)
      parts.box(receiver,m.dark,x,.016,z,.128,.032,.128)
      parts.box(waiting,m.yellow,x,rest+.081,z,.086,.042,.076)
      parts.box(received,m.green,x,rest+.081,z,.086,.042,.076)
    }
    const stop = group(root)
    stops.push(stop)
    for (const a of signs) {
      parts.box(root,m.frame,s*(L/2+.077),rest*.5,W*a*.323,.088,rest,.116)
      parts.box(root,m.zinc,s*(L/2+.077),rest*.73,W*a*.323,.127,.037,.053)
      parts.box(stop,m.yellow,s*.021,rest+.016,W*a*.323,.042,.202,.092)
      parts.box(stop,m.rubber,s*.005,rest+.056,W*a*.323,.01,.074,.101)
    }
    parts.box(root,m.zinc,L*s*.282,.004,(p.move+.13)/2,.071,.008,W+p.move+.34)
    parts.box(root,m.dark,L*s*.282,.009,(p.move+.13)/2,.024,.002,W+p.move+.34)
    for (const [x,z] of [[0,0],[sourceX,sourceZ],[0,p.move]]) {
      parts.box(root,m.yellow,x+s*(L/2+.14),.002,z,.029,.004,W+.38)
    }
  }
  return (q: Pose) => {
    stops.forEach((stop,i) => {stop.position.x = signs[i]*(L/2+.079*(1-q.locator))})
    received.visible = q.support === 'receiver'
    waiting.visible = !received.visible
  }
}

function shuttle(parts: Parts, root: Group, p: Layout) {
  const {length:L, width:W, slot} = p
  const cart = group(root)
  const forks = group(cart)
  cart.name = 'shuttle'
  forks.name = 'forks'
  const wheels: Group[] = []
  const radius = .078
  // Reserve wheel wells outside the drive housing. The upper plate clears
  // the rail-mounted tyres and supports the fixed lift sleeves.
  const plate = .192
  parts.box(cart,m.dark,0,.125,0,L*.564-.13,.09,W*.77)
  parts.box(cart,m.painted,0,plate-.011,0,L*.674,.022,W*.83)
  for (const s of signs) {
    parts.cylinder(cart,m.zinc,0,radius+.01,W*s*.329,.038,L*.564,'x')
    parts.box(cart,m.frame,0,.132,s*.425*W,L*.62,.117,.04)
    for (const a of signs) {
      const wheel = group(cart,L*s*.282,radius+.01,W*a*.329)
      parts.cylinder(wheel,m.rubber,0,0,0,2*radius,.09,'x')
      parts.cylinder(wheel,m.zinc,0,0,0,1.37*radius,.1,'x')
      parts.cylinder(wheel,m.dark,0,radius*.32,0,radius*.3,.108,'x')
      wheels.push(wheel)
      parts.box(cart,m.yellow,L*a*.258,.131,s*(.425*W+.021),.084*L,.051,.01)
      parts.box(cart,m.green,L*a*.18,.131,s*(.425*W+.021),.038*L,.025,.01)
    }
  }
  const pistons = group(cart,0,plate)
  const crossbarDepth = .053
  for (const x of p.forkXs) {
    for (const a of signs) {
      parts.cylinder(pistons,m.zinc,x,.5,a*.264*W,.061,1)
      parts.cylinder(cart,m.yellow,x,plate+.022,a*.264*W,.083,.044)
    }
    parts.box(forks,m.dark,x,-slot/2-.053,0,p.forkWidth,slot+.01,W*.795)
    parts.box(forks,m.yellow,x,-.024,0,p.forkWidth,.048,W*.94)
    parts.box(forks,m.zinc,x,-.024,W*.469,p.forkWidth*.68,.026,.012)
  }
  parts.box(forks,m.frame,0,-slot-.06,0,.706*L,crossbarDepth,W*.84)
  return (q: Pose) => {
    cart.position.z = q.trolley.z
    forks.position.y = q.trolley.y
    pistons.scale.y = q.trolley.y-slot-.06-crossbarDepth/2-plate
    for (const wheel of wheels) wheel.rotation.x = q.trolley.z / radius
  }
}

function gantry(parts: Parts, root: Group, p: Layout) {
  const {length:L, width:W, sourceX, sourceZ, rail} = p
  const span = L - sourceX + .36, rear = sourceZ - W/2 - .27
  const track = group(root,sourceX/2,0,rear)
  for (const s of signs) {
    const x = s*span/2
    parts.box(track,m.frame,x,rail/2,0,.132,rail,.156)
    parts.box(track,m.painted,x,rail/2,.085,.079,rail,.018)
    parts.box(track,m.dark,x,.026,0,.274,.052,.35)
    parts.box(track,m.yellow,x,.244,0,.159,.41,.176)
    for (let j=0; j<3; j++) {
      parts.box(track,m.dark,x,.132+.105*j,.09,.158,.044,.008,0,0,.22)
    }
  }
  parts.box(track,m.frame,0,rail+.097,0,span+.141,.167,.129)
  parts.box(track,m.zinc,0,rail+.188,0,span+.141,.026,.158)
  parts.box(track,m.painted,0,rail+.024,0,span+.141,.029,.169)
  const bridge = group(root)
  parts.box(bridge,m.dark,0,rail+.179,rear,.29,.086,.26)
  parts.box(bridge,m.yellow,0,rail+.1,rear+.08,.22,.19,.182)
  const run = .5*W-rear+.13
  parts.box(bridge,m.frame,0,rail+.088,rear+run/2,.118,.137,run)
  parts.box(bridge,m.zinc,0,rail+.017,rear+run/2,.152,.025,run)
  parts.box(bridge,m.yellow,0,rail+.086,rear+run,.136,.144,.042)
  const hoist = group(bridge)
  const spanX = Math.min(.18,Math.max(.043,(p.coil ? p.w : p.l)*.27))
  const spread = p.coil ? [0,spanX] : [spanX,0]
  parts.box(hoist,m.painted,0,rail-.049,0,.16+2*spread[0],.108,.16+2*spread[1])
  const cable = group(hoist)
  for (const s of signs) {
    const x = s*spread[0], z = s*spread[1]
    parts.cylinder(hoist,m.yellow,x,rail-.072,z,.107,.143,p.coil ? 'x' : 'z')
    for (const a of signs) {
      parts.cylinder(cable,m.dark,x+(p.coil ? a*.033 : 0),.5,z+(p.coil ? 0 : a*.033),.011,1)
    }
  }
  const {node,jaws} = spreader(parts,root,p)
  return (q: Pose) => {
    const {x,y,z} = q.tool
    bridge.position.x = x
    hoist.position.z = z
    cable.position.y = y+p.head+.064
    cable.scale.y = rail-.064-cable.position.y
    node.position.set(x,y,z)
    jaws.forEach((bar,i) => {bar.position.z = signs[i]*p.open*(1-q.closed)})
  }
}

export function workcell(p: Layout) {
  const root = new Group(), parts = new Parts()
  const stops = supports(parts,root,p)
  const handler = gantry(parts,root,p)
  const truck = shuttle(parts,root,p)
  platform(parts,root,p,true)
  const target = platform(parts,root,p,false)
  target.base.name = 'carrier'
  const articles = p.stations.map((_,i) => article(parts,root,p,i))
  parts.bake()
  function update(q: Pose) {
    stops(q)
    handler(q)
    truck(q)
    target.tighten(q.fixed)
    target.base.position.copy(q.carrier)
    articles.forEach((item,i) => item.position.copy(q.articles[i].point))
  }
  return {root,update}
}
