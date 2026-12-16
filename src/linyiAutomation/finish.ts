import type { Shift,Trip } from './types'

type Paint='box'|'round'|'steel'|'light'|'x'|'y'|'z'|'slat'|'mark'|'strip'|'bumper'
type Build=(key:string,x:number,y:number,z:number,w:number,d:number,h:number,color:number,type?:Paint,tag?:string)=>void
const dark=0x233948, frame=0x456276, silver=0x9caeb5, orange=0xf6a52e, aqua=0x097973
const flash=0x32f5be, cream=0xe6eeeb, black=0x172632

function body(add:Build,trip:Trip) {
  const [length,width,height]=trip.box
  const t=trip.id,hood=t+'.SHELL',mx=width/2,mid=-length/2
  // An open longitudinal section at the loading bay. Both side skins and the roof are visible in the yard.
  add(t,0,-length+26,1560,width+96,48,height-1560,cream,'slat')
  add(t,0,-length+57,1560,width,40,120,frame)
  for(const s of [-1,1]){
    const x=s*(mx+32)
    const key=s===-1?t:hood
    add(key,x,mid,208,56,length-88,height-265,s===-1?0xb6c8c9:0xdbe4e4)
    add(key,x-s*32,mid,1200,9,length-92,135,0x93a3a9,'steel')
    add(key,x-s*38,mid,1234,12,length-96,45,frame)
    add(key,x-s*31,mid,243,8,length-72,226,0x8f9da5)
    for(let y=-length+370;y<-217;y+=465){
      add(key,x-s*23,y,494,16,49,height-540,0x9fb3ba)
      add(key,x+s*32,y,217,9,43,height-306,0xacbfc6)
      add(t,x+s*37,y,-158,10,280,62,0xf0ebd4)
      add(t,x+s*38,y-90,-158,13,102,62,0xe05245)
    }
    add(key,x+s*42,mid,345,19,length-137,368,aqua)
    add(key,x+s*42,mid,743,19,length-137,33,orange)
    add(t,x,mid,height-105,82,length,100,frame)
    add(t,x,-109,247,88,132,height-250,silver,'steel')
    add(t,s*(trip.door[0]/2+32),-20,255,43,28,height-354,dark)
    add(t,x,-length+100,1590,87,94,height-1590,silver,'steel')
    for(let j=0;j<5;j++)add(t,x,-33,484+j*470,105,25,69,frame)
    add(t,s*1130,-length-592,197,143,423,565,0xadbbbd,'round')
    add(t,s*1193,-length-592,328,40,311,250,frame)
    add(t,s*1193,-length-479,195,48,273,24,s===1?cream:aqua)
    add(t,s*1191,-length-1250,262,38,1020,48,aqua)
    add(t,s*1191,-length-1050,383,33,670,35,orange)
  }
  add(t,0,-127,height-100,width+100,96,100,silver,'steel')
  add(t,0,-41,height-12,2360,72,12,frame)
  for(const j of [-1,1])add(t+'.BACKING',j*1200,-37,-238,73,13,28,0xfff2b3,'light')
  add(hood,0,mid,height,2550,length-3,74,0xe2eaea)
  for(let y=-length+220;y<-80;y+=2290)add(hood,0,y,height+74,2510,75,19,0xb8cacc)
  add(hood,0,mid,height+74,465,length-50,7,0xCCD7D9)
  for(let x=-960;x<=980;x+=385)add(t,x,mid,-1,11,length-125,1,frame)
  for(let y=-length+1400;y<-1350;y+=1290)add(t,0,y,-1,width-57,15,1,0x63757f)
}

export function finishPlant(add:Build,shift:Shift){
  // Trim is visual only. It adds no travel time and introduces no new corridor or cargo support.
  for(const tr of shift.trips)body(add,tr)
  for(let i=0;i<2;i++){
    const g='G'+(i+1),f='F'+(i+1),c='C'+(i+1),fb=f+'base'
    const dock=shift.geom.dock[i],track=shift.geom.stagingRails[i]
    const anchor=shift.geom.slot[i]
    const middle=(track[0]+track[1])/2-anchor
    for(const j of [-1,1]){
      // Flanges, servo housings and bolted end carriages.
      const rail=track[j===-1?0:1]-anchor
      add(g+'beam',rail,-159,137,408,255,148,0x1a6e72,'round')
      add(g+'beam',rail,-306,149,283,53,104,frame,'steel')
      add(g+'beam',rail,139,318,152,124,37,orange)
      add(g+'beam',rail,139,355,88,88,82,flash,'light')
      add(g+'beam',rail,337,134,426,21,117,0xe9bc61,'strip')
      add(g+'beam',middle,406*j,281,8510,15,20,0xb06019)
      add(g+'beam',middle,406*j,341,8580,11,9,0xfdd580)
      for(let n=0;n<22;n++)add(g+'beam',middle-4160+n*394,j*413,162,25,18,25,0x82502a,'y')
      add(g+'beam',middle,421*j,136,1230,27,182,dark)
      add(g+'beam',middle,438*j,143,1120,12,168,cream,'mark')
      for(const s of [-1,1]){
        add(g+'beam',middle+s*708,j*420,146,154,16,149,0xeeb735,'strip')
        add(g+'motor',s*259,320*j,137,128,34,39,0x435365)
      }
      const jaw=g+(j<0?'L':'R')
      add(jaw,0,341,1124,62,8,304,orange,'strip')
      add(jaw,j*31,280,492,3,92,397,0xe0aa40,'strip')
      add(jaw,0,344,241,61,8,44,flash,'light')
      for(const yy of [-280,280]){
        add(jaw,j*29,yy,585,6,111,80,dark)
        add(jaw,j*31,yy,670,3,62,741,silver,'steel')
        for(const z of [892,1470,1602])add(jaw,j*31,yy,z,11,20,20,0xdfdfda,'x')
        add(jaw,-j*193,yy,72,118,115,8,orange)
      }
      add(g,j*467,163,1875,354,9,42,orange,'strip')
      add(g,j*524,161,1831,172,17,15,flash,'light')
      add(g,j*163,28,1956,18,147,38,silver,'steel')
      add(c+'base',j*282,0,41,43,771,14,flash,'light')
      add(c+'base',j*310,0,113,28,360,14,0xffbd45,'light')
      add(c+'base',0,j*485,53,357,7,18,flash,'light')
      add(c,0,j*331,-3,356,139,1,0xc3d4d9,'strip')
      add(c,0,j*459,-24,381,45,11,orange,'strip')
      add(c,j*281,0,-4,66,647,2,aqua)
      add(fb,j*487,1738,433,48,611,197,0x172f40,'bumper')
      add(fb,j*505,1822,525,13,423,34,0xe7eee9)
      add(fb,j*480,2159,692,13,271,63,0xf8b038,'strip')
      add(fb,j*381,1054,386,49,151,1100,0x213747)
      add(fb,j*328,1021,455,39,39,1310,0x9fbbca,'z')
      add(fb,j*376,987,1716,107,52,76,flash,'light')
      add(fb,j*257,2214,680,130,235,50,0xefb846)
      add(fb,j*296,824,2012,98,98,107,frame,'z')
      for(let k=0;k<12;k++)add(fb,j*463,1436+50*k,701,34,17,78,0xaa6225)
      if(j>0)add(fb,0,789,1109,449,123,105,black)
      if(j>0)add(fb,0,711,1133,272,43,74,0x09575e)
      add(fb,j*68,684,1140,50,24,50,black,'y')
      add(fb,j*68,676,1150,28,8,28,0x94d1bb,'y')
      // Dock jambs, bumpers and bay status lamps. The central path remains open.
      add('',dock+j*2100,236,50,231,127,664,0x232f38,'strip')
      add('',dock+j*2211,391,0,151,151,890,orange,'z')
      add('',dock+j*2211,391,220,154,154,167,black,'z')
      add('',dock+j*2211,391,889,153,153,36,black,'z')
      add('',dock+j*2045,125,891,261,158,660,dark)
      const bay='N'+(i+6)
      for(let n=0;n<3;n++){
        add('',dock+j*2045,222,967+183*n,99,43,99,0x172a32,'y')
        add(bay+'.'+['DOCKED','BUSY','FAULT'][n],j*2045,245,975+183*n,81,8,81,[0x25eac0,0xffb148,0xff4f3e][n],'light')
      }
      add(bay+'.ARRIVING',j*1870,333,2338,119,14,72,0x62ffdc,'light')
      add(bay+'.DISPATCH',j*1870,333,2338,119,14,72,0x62ffdc,'light')
      add('',dock+j*1568,105,0,161,100,2980,frame)
      add('',dock+j*1568,163,318,158,15,722,0xf4d258,'strip')
    }
    add(g,0,171,1827,326,26,122,dark)
    add(g,0,188,1840,295,8,91,cream,'mark')
    add(fb,0,2358,527,569,18,119,frame)
    add(fb,0,2368,535,480,14,105,cream,'mark')
    add(fb,0,1947,816,262,235,34,black,'round')
    add(fb,0,1947,850,194,194,42,0x647d8e,'z')
    add(fb,0,1947,892,158,158,71,0x16525c,'z')
    add(fb,0,1947,960,160,160,23,0xcfe7ea,'z')
    add(fb,0,2357,476,778,23,33,0xf36b4b,'light')
    add('',dock,240,3448,3650,45,46,0xd9e8eb,'light')
  }

  // Traffic islands stay outside all truck, dock and loader envelopes.
  for(const x of [54000,63000,71700]){
    for(const y of [-52300,-29500,-12800]){
      add('',x,y,-1100,1040,5640,145,0x52666d,'round')
      add('',x,y,-955,910,5440,78,0xc9c8b8,'round')
      for(const s of [-1,1]){
        add('',x,y+s*2300,-877,161,161,705,orange,'z')
        add('',x,y+s*2300,-460,164,164,173,black,'z')
        add('',x,y+s*2300,-172,167,167,24,silver,'z')
      }
      add('',x,y,-877,303,303,59,dark)
      add('',x,y,-818,125,125,5110,silver,'z')
      add('',x,y,4234,169,1560,94,frame)
      for(const s of [-1,1]){
        add('',x,y+s*630,4119,302,410,118,frame,'round')
        add('',x,y+s*630,4106,264,351,18,cream,'light')
      }
      if(y===-12800)continue
      add('',x,y-730,-877,676,480,1169,0xa9babb,'round')
      add('',x,y-489,-828,586,23,1007,cream)
      add('',x,y-466,-167,351,24,119,frame)
      for(let j=0;j<5;j++)add('',x,y-472,-704+j*45,360,19,21,silver)
    }
  }
  // Side-mounted optical heads face the lanes. Cabinets stay off all conveyor paths.
  for(let i=0;i<shift.geom.feederLanes;i++){
    const x=shift.geom.feeder[0]+shift.geom.feederPitch[0]*i
    for(const s of [-1,1]){
      add('',x+s*660,59990,0,109,140,928,frame)
      add('',x+s*660,59990,0,132,195,21,dark)
      add('',x+s*660,59990,347,127,146,127,orange)
      add('',x+s*660,59990,853,143,188,217,aqua)
      add('',x+s*585,59990,915,12,107,61,0x86cfda,'steel')
      add('',x+s*660,59990,1070,111,83,23,flash,'light')
    }
  }
  // Beam drives and guard plates sit outside the carton and empty-pallet paths.
  for(const s of [-1,1]){
    add('',13500,68500+s*975,765,138,16,732,0xe9b553,'strip')
    for(const x of [8780,13600]){
      add('',x,20800+s*978,847,155,157,49,cream)
      add('',x,20800+s*978,900,154,157,70,black)
      add('',x,20800+s*978,972,155,157,42,cream)
    }
    add('',17360,20800+s*1230,449,196,196,420,orange,'strip')
    add('',17360,20800+s*1230,2190,222,212,243,frame,'round')
    add('',17360,20800+s*1230,2389,236,219,38,flash,'light')
    for(let j=0;j<5;j++)add('',17360,20800+s*1340,2210+j*32,163,13,11,silver)
    for(const y of [17650,19350]){
      add('',12500+s*930,y,770,118,125,365,0xefa740,'strip')
      add('',12500+s*930,y,1570,124,118,64,aqua)
      add('',12500+s*930,y,1634,128,115,37,flash,'light')
    }
  }
  // Sheet metal cladding, glazed clerestory, cable trays and lighting runs around the cross-dock.
  for(const [start,end] of [[0,56200],[60800,65200],[69800,72000]]){
    const m=(start+end)/2,width=end-start
    add('',m,0,1118,width,165,1447,0xbac9cb)
    add('',m,0,2565,width,195,85,frame)
    add('',m,0,2650,width,75,965,0x678794)
    add('',m,0,3614,width,197,688,0xe0e6e2)
    add('',m,0,4220,width,264,154,frame)
    for(let x=start+94;x<end-40;x+=454)add('',x,89,1118,14,18,1439,0x95abae)
    for(let x=start+90;x<end-55;x+=1280)add('',x,27,2585,69,140,1127,dark)
    add('',m,105,3165,width,34,43,frame)
    add('',m,116,716,width,32,131,aqua)
    add('',m,142,4036,width,176,49,silver)
    for(let x=start+1110;x+780<end;x+=3181)add('',x,204,3986,1550,108,55,0xe9ffff,'light')
  }
  for(const side of [0,72000]){
    for(let i=0;i<8;i++){
      const start=i*9000
      if(side===0&&(i===2||i===5))continue
      add('',side,start+4500,1120,167,8840,949,0xaabdbf)
      add('',side,start+4500,2069,230,8950,103,aqua)
      for(let j=0;j<5;j++){
        add('',side,start+943+j*1740,2172,95,1690,1290,0x79a0a8)
        add('',side,start+943+j*1740,3470,125,1699,774,0xc1d0d0)
        add('',side,start+113+j*1740,2172,160,78,2236,dark)
      }
      add('',side,start+4500,4220,246,8920,189,frame)
    }
  }
}
