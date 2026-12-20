// Reproject the three bands on drag. Between gestures, animate only the lights.
const canvas = document.querySelector('canvas')
const ctx = canvas.getContext('2d')
const still = document.createElement('canvas')
const size = 660
const resolution = 2
canvas.width = canvas.height = still.width = still.height = size * resolution
const base = still.getContext('2d')
base.scale(resolution, resolution)
ctx.scale(resolution, resolution)

const {sin, cos, PI, min, max, abs} = Math
const TAU = PI * 2
let seed = 43536
function random(){
  seed = (1664525*seed+1013904223) >>> 0
  return seed / 4294967296
}

// A small, shaded sprite for each band and brightness. Draw back to front.
function pigments(color) {
  const atlas = document.createElement('canvas')
  atlas.width = 512
  atlas.height = 16
  const c = atlas.getContext('2d')
  for (let i=0; i<32; i++) {
    const v = i/31, x = i*16+8
    const paint = f => 'rgb('+color.map(b=>min(255,Math.round(v*b*f+v**6*160*f))).join(',')+')'
    const grad = c.createRadialGradient(x-2.6,5,0,x,8,7.7)
    grad.addColorStop(0,paint(1.9))
    grad.addColorStop(.28,paint(1.28))
    grad.addColorStop(.76,paint(.91))
    grad.addColorStop(1,paint(.43))
    c.fillStyle = grad
    c.beginPath()
    c.arc(x,8,7.75,0,TAU)
    c.fill()
  }
  return atlas
}
const atlas = [[35,99,255],[100,166,255],[211,223,250]].map(pigments)
let yaw = -.42, pitch = .22
const roll = .42
function rotate(x,y,z) {
  const a = x*cos(yaw)+z*sin(yaw), b = z*cos(yaw)-x*sin(yaw)
  const c = y*cos(pitch)-b*sin(pitch)
  return [a*cos(roll)-c*sin(roll), a*sin(roll)+c*cos(roll), y*sin(pitch)+b*cos(pitch)]
}
function project(k,u,v,tube) {
  const q = .505+k*.255, depth = .093*sin(u*2+.7*k)+.025*cos(4*u)+.07*(1-k)
  const [x,y,z] = rotate((.751*q+tube*cos(v))*cos(u),(q+tube*cos(v))*sin(u),depth+tube*sin(v))
  const p = size*.403/(1-z*.125)
  return [size*.5+p*x,size*.49+p*y,z,p]
}
function light(c,x,y,r,opacity) {
  const color = c.createRadialGradient(x,y,0,x,y,r)
  color.addColorStop(0,'rgba(166,210,255,'+opacity+')')
  color.addColorStop(.4,'rgba(90,162,255,'+opacity*.25+')')
  color.addColorStop(1,'rgba(72,130,255,0)')
  c.fillStyle = color
  c.fillRect(x-r,y-r,2*r,2*r)
}
function paint() {
  seed=43536
  base.clearRect(0,0,size,size)
  const points = []
  for (let k=0;k<3;k++) {
    const strands=22+k*2, n=239+80*k
    for (let j=0;j<strands;j++) for (let i=0;i<n;i++) {
      const u=TAU*(i+random()*.26+j*.28)/n
      const v=TAU*(j+(random()-.5)*.30)/strands+.83*sin(u*3)+2*u
      const puff=random()<.08, cloud=puff?random()**3:0
      const tube=(.087+.012*k)*(1+.17*sin(4*u+k)+.06*sin(11*u+v*3)+cloud*2.7)
      const [x,y,z,p]=project(k,u,v,tube)
      const r=p*(.0044+random()**2*.0047)*(puff?.62:1)*(random()<.015?1.55:1)
      const shine=random()
      if (!k && (i*.61803398875+j*.38139)%1>.4) continue
      const [nx,ny,nz]=rotate(cos(u)*cos(v),sin(u)*cos(v),sin(v))
      const spec=max(0,-nx*.56-ny*.72+nz*.4), rim=1-abs(nz)
      const reflection=max(0,nx*.57+ny*.64+nz*.52)
      const lum=.22+.20*shine+.18*rim*rim+.37*spec+.15*max(0,nz)+.32*reflection**6+.16*sin(u*3+k+.1)
      const value=lum*(1-cloud*.72)*(k?1:.745)
      points.push({x,y,z,k,r,shine,index:min(31,max(0,Math.floor(31*value)))})
    }
  }
  base.fillStyle='#9ab5ff'
  for (let i=0;i<670;i++) {
    const x=random(), y=random(), r=random()**2
    base.globalAlpha=r*.63*sin(x*PI)*sin(y*PI)
    base.fillRect(size*x,size*y,r+.35,r+.35)
  }
  base.globalAlpha=1
  for (const {x,y,k,r,index} of points.sort((a,b)=>a.z-b.z)) {
    base.drawImage(atlas[k],index*16,0,16,16,x-r,y-r,r*2,r*2)
  }
  base.globalCompositeOperation='lighter'
  for (const {x,y,z,r,shine} of points) {
    if (z>=-.02 && shine>.991) {
      const u=(shine-.991)/.009
      light(base,x,y,r*(3+5*u),u*u*.52)
    }
  }
}
paint()

const reduced = matchMedia('(prefers-reduced-motion: reduce)')
const pause=document.querySelector('#pause')
let drag, dirty=false
let frame, last = -100
function draw(time) {
  const stillFrame=reduced.matches || pause.checked
  if (!stillFrame && !document.hidden) frame=requestAnimationFrame(draw)
  if (time-last<40) return
  if (dirty){paint();dirty=false}
  last=time
  ctx.clearRect(0,0,size,size)
  const drift=stillFrame?0:2.5*sin(time/1580)
  ctx.drawImage(still,-drift,-drift,size+2*drift,size+2*drift)
  if (stillFrame) return
  ctx.globalCompositeOperation='lighter'
  for (let k=0;k<3;k++) {
    const u=time*(.00034-k*.000046)+2.9*k
    const [x,y]=project(k,u,.83*sin(u*3)+2*u,.088)
    light(ctx,x,y,55,.18+.08*sin(u*3))
    for(let i=0;i<9;i++){
      const [a,b]=project(k,u-i*.027,.83*sin(u*3)+2*u-i*.1,.089)
      const opacity=(1-i/9)*(.45+.28*sin(u*3))
      ctx.fillStyle='rgba(222,240,255,'+opacity+')'
      ctx.beginPath()
      ctx.arc(a,b,1.35,0,TAU)
      ctx.fill()
      light(ctx,a,b,10,opacity*.46)
    }
  }
  ctx.globalCompositeOperation='source-over'
}
function refresh() {
  cancelAnimationFrame(frame)
  last=-100
  draw(performance.now())
}
reduced.addEventListener('change',refresh)
pause.addEventListener('change',refresh)
canvas.addEventListener('pointerdown',e=>{
  if(document.body.dataset.view!=='landing'||drag||e.button!==0) return
  drag={id:e.pointerId,x:e.clientX,y:e.clientY,yaw,pitch}
  canvas.setPointerCapture(e.pointerId)
})
canvas.addEventListener('pointermove',e=>{
  if(drag?.id!==e.pointerId) return
  yaw=drag.yaw+(e.clientX-drag.x)*4/canvas.clientWidth
  pitch=min(.78,max(-.78,drag.pitch+(e.clientY-drag.y)*2/canvas.clientHeight))
  dirty=true
  if(reduced.matches||pause.checked) refresh()
})
canvas.addEventListener('lostpointercapture',()=>{drag=null})
document.querySelector('#begin').addEventListener('click',()=>{
  yaw=-.42
  pitch=.22
  dirty=true
  pause.checked=false
  refresh()
})
document.addEventListener('visibilitychange',refresh)
refresh()
