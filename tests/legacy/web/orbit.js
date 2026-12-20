// A tilted ring drawn from offset cross-sections, no external assets.
const c = document.querySelector('#orbit').getContext('2d')
const tau = Math.PI * 2
c.translate(516, 265)
c.scale(1.78, 1.78)
c.rotate(0.85)
c.globalCompositeOperation = 'lighter'
for (let j = 0; j < 136; j++) {
  const a = j / 136 * tau
  const r = 41 + 10 * Math.sin(2 * a - 0.7)
  const glow = 0.36 + 0.64 * (1 + Math.cos(2 * a + 0.6)) / 2
  c.beginPath()
  for (let k = 0; k <= 96; k++) {
    const b = tau * k / 96
    const x = (75 + r * Math.cos(b)) * Math.cos(a)
    const y = (109 + r * Math.cos(b)) * Math.sin(a)
    const z = r * Math.sin(b)
    c.lineTo(x * 0.92 + z * 0.58, y * 0.84 + z * 0.55)
  }
  c.lineWidth = 0.85
  c.strokeStyle = 'rgba(28,94,255,' + (glow * 0.82) + ')'
  c.stroke()
}
