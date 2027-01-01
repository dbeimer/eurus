import { useEffect, useRef } from 'react'
import { thinkingLevel } from '../hooks/useSounds'

/** The only thing read from an AnalyserNode: the samples being heard right now. */
export type VoiceSource = Pick<AnalyserNode, 'getFloatTimeDomainData' | 'fftSize' | 'context'>

interface VoiceWaveProps {
  /** The user's microphone; undefined while muted. */
  mic?: VoiceSource
  /** Eurus' voice. */
  agent?: VoiceSource
  /** No voice yet, but Eurus is on it: a light travels the line and, where it passes, the line
   *  ripples with each peak of the thinking sound. With that sound off it travels calm and flat. */
  thinking?: boolean
  dim?: boolean
}

// The shape IS the sound: its loudness over the last seconds, drawn as mirrored contours that
// open with each syllable and close into a line in the silences. Nothing moves without audio.
// The user's voice enters on the right and travels left; Eurus' is born in the centre and
// spreads to both sides. Three contours: the whole voice, its low part and its high part.
const STEP = 1 / 60 // seconds between stored levels
const KEPT = 180
const COLUMNS = 256
// ponytail: feel knobs, tuned by eye on recorded speech.
const MIC = { seconds: 2.1, start: 0.74, gate: 0.005, quietest: 0.025 }
const AGENT = { seconds: 1.35, gate: 0.002, quietest: 0.06 }

type Level = [number, number, number]

/** One voice: its recent levels, newest first, scaled to its own recent peak. */
class Voice {
  levels: Level[] = Array.from({ length: KEPT }, () => [0, 0, 0])
  private peaks: Level
  private samples = new Float32Array(0)
  constructor(private gate: number, private quietest: number) { this.peaks = [quietest, quietest, quietest] }

  push(source?: VoiceSource) {
    this.levels.pop()
    this.levels.unshift(source ? this.measure(source) : [0, 0, 0])
  }

  private measure(source: VoiceSource): Level {
    if (this.samples.length !== source.fftSize) this.samples = new Float32Array(source.fftSize)
    source.getFloatTimeDomainData(this.samples)
    const rate = source.context.sampleRate
    const kLow = 1 - Math.exp((-2 * Math.PI * 450) / rate), kHigh = 1 - Math.exp((-2 * Math.PI * 1800) / rate)
    let low = 0, below = 0
    const sum = [0, 0, 0]
    for (const s of this.samples) {
      low += kLow * (s - low)
      below += kHigh * (s - below)
      sum[0] += s * s
      sum[1] += low * low
      sum[2] += (s - below) ** 2
    }
    return sum.map((v, i) => {
      const rms = Math.max(0, Math.sqrt(v / this.samples.length) - this.gate)
      // Own gain per voice: a quiet mic fills the bar as much as a loud one.
      const floor = this.quietest * (i === 2 ? 0.4 : 1)
      this.peaks[i] = Math.max(floor, rms, this.peaks[i] * 0.9975)
      return rms / this.peaks[i]
    }) as Level
  }

  /** The contours of this frame, newest first. The valley around each moment is mostly taken out,
   *  so syllables that run together still open and close one by one. */
  contours(): number[][] {
    return [0, 1, 2].map((i) => {
      const loud = blur(this.levels.map((l) => l[i]), 2.6)
      const valley = blur(loud.map((_, k) => Math.min(...loud.slice(Math.max(0, k - 10), k + 11))), 5)
      return loud.map((v, k) => Math.max(0, v - 0.8 * valley[k]) * 1.3)
    })
  }
}

function blur(values: number[], sigma: number): number[] {
  const reach = Math.ceil(sigma * 2.5)
  return values.map((_, at) => {
    let total = 0, weight = 0
    for (let k = Math.max(0, at - reach); k <= Math.min(values.length - 1, at + reach); k++) {
      const w = Math.exp(-((k - at) ** 2) / (2 * sigma * sigma))
      total += w * values[k]
      weight += w
    }
    return total / weight
  })
}

const between = (values: number[], at: number) => {
  const k = Math.floor(at)
  return (values[k] ?? 0) * (1 - at + k) + (values[k + 1] ?? 0) * (at - k)
}

const smooth = (a: number, b: number, v: number) => {
  const t = Math.min(1, Math.max(0, (v - a) / (b - a)))
  return t * t * (3 - 2 * t)
}

const light = matchMedia('(prefers-color-scheme: light)') // read each frame: follows a system switch
const VERTEX = 'attribute vec2 p; void main() { gl_Position = vec4(p, 0.0, 1.0); }'
const FRAGMENT = `
precision highp float;
uniform vec2 uRes;
uniform float uDpr, uTime, uGlow, uThinking, uThink, uPhase, uInk; // uInk: 1 white (dark theme), 0 black (light)
uniform sampler2D uWave; // x: across the bar; r, g, b: height of each contour
vec3 heights(float x) { return texture2D(uWave, vec2(x, 0.5)).rgb * uRes.y * 0.2; } // the rest is room for the glow
void main() {
  float x = gl_FragCoord.x / uRes.x;
  float y = abs(gl_FragCoord.y - uRes.y * 0.5); // mirrored
  vec3 h = heights(x);
  // Thinking: the travelling light, moved by the sound's level instead of the clock, and the
  // ripple it raises under itself. Neither a beat nor the shape of a voice.
  float sweep = exp(-pow((fract(uPhase) * 1.5 - 0.25 - x) * 7.0, 2.0));
  h += uThinking * uThink * sweep * uRes.y * 0.075 * (0.5 + 0.5 * sin(x * 90.0 - uPhase * 40.0));
  float e = 1.5 / ${COLUMNS}.0;
  vec3 slope = (heights(x + e) - heights(x - e)) / (2.0 * e * uRes.x);
  vec3 d = abs(y - h) / sqrt(1.0 + slope * slope) / uDpr; // distance to each contour, in points
  vec3 line = 1.0 - smoothstep(0.35, 1.25, d);
  vec3 halo = exp(-d / 2.6) * 0.34 + exp(-d / 8.0) * 0.15;
  vec3 open = smoothstep(0.0, 9.0 * uDpr, h);
  // Light held inside each lobe, denser towards its contour.
  vec3 r = clamp(y / max(h, 1.0), 0.0, 1.0);
  vec3 fill = open * (1.0 - smoothstep(h - uDpr, h + uDpr, vec3(y))) * (0.08 + 0.30 * r * r * r);
  float light = dot(line, vec3(0.95, 0.20, 0.24))
    + dot(halo * (0.35 + 0.65 * open), vec3(1.0, 0.25, 0.25))
    + dot(fill, vec3(1.0, 0.42, 0.35));
  float ends = smoothstep(0.0, 0.22, x) * smoothstep(0.0, 0.16, 1.0 - x);
  ends *= 1.0 - smoothstep(0.55, 1.0, y / (uRes.y * 0.5)); // the glow dies before the canvas does
  light *= ends * uGlow * mix(1.0, 0.35 + (0.9 + 1.5 * uThink) * sweep, uThinking);
  float a = 1.0 - exp(-1.5 * light);
  gl_FragColor = vec4(vec3(a * uInk), a); // premultiplied, white or black as the theme
}`

function program(gl: WebGLRenderingContext): WebGLProgram | null {
  const prog = gl.createProgram()
  if (!prog) return null
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
    const shader = gl.createShader(type)
    if (!shader) return null
    gl.shaderSource(shader, source)
    gl.compileShader(shader)
    gl.attachShader(prog, shader)
  }
  gl.linkProgram(prog)
  if (gl.getProgramParameter(prog, gl.LINK_STATUS)) return prog
  console.error('[voice-wave]', gl.getProgramInfoLog(prog))
  return null
}

/** Reads the sound on every frame, outside React. */
export default function VoiceWave(props: VoiceWaveProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const live = useRef(props)
  useEffect(() => { live.current = props })
  useEffect(() => {
    const canvas = canvasRef.current
    const gl = canvas?.getContext('webgl', { alpha: true, premultipliedAlpha: true, antialias: false })
    const prog = gl && program(gl)
    if (!canvas || !gl || !prog) return
    gl.useProgram(prog)
    const buffer = gl.createBuffer()
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW)
    const p = gl.getAttribLocation(prog, 'p')
    gl.enableVertexAttribArray(p)
    gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0)
    const texture = gl.createTexture()
    gl.bindTexture(gl.TEXTURE_2D, texture)
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value)
    const at = (name: string) => gl.getUniformLocation(prog, name)
    const u = { res: at('uRes'), dpr: at('uDpr'), time: at('uTime'), glow: at('uGlow'), thinking: at('uThinking'), think: at('uThink'), phase: at('uPhase'), ink: at('uInk') }

    const mic = new Voice(MIC.gate, MIC.quietest), agent = new Voice(AGENT.gate, AGENT.quietest)
    const columns = new Uint8Array(COLUMNS * 4)
    let pending = 0, time = 0, glow = 0, thinking = 0, think = 0, phase = 0, last = performance.now(), frame = 0
    const draw = (now: number) => {
      frame = requestAnimationFrame(draw)
      const dt = Math.min(0.1, (now - last) / 1000)
      last = now
      time += dt
      for (pending += dt; pending >= STEP; pending -= STEP) {
        mic.push(live.current.mic)
        agent.push(live.current.agent)
      }
      const part = pending / STEP // scrolls between two stored levels
      const ease = 1 - Math.exp(-dt / 0.25)
      glow += ((live.current.dim ? 0.4 : 1) - glow) * ease
      thinking += ((live.current.thinking ? 1 : 0) - thinking) * ease
      // The sound's level, or a calm steady one while it has not started or is turned off.
      think += ((live.current.thinking ? thinkingLevel() || 0.22 : 0) - think) * (1 - Math.exp(-dt / 0.05))
      phase += dt * (0.18 + think * 1.3) // each peak pushes the light along; no fixed rhythm
      if (thinking < 0.01) phase = 0 // stays small: the shader keeps its precision

      const mine = mic.contours(), its = agent.contours()
      for (let c = 0; c < COLUMNS; c++) {
        const x = (c / (COLUMNS - 1)) * 2 - 1
        const micAge = (MIC.start - x) / (MIC.start + 0.95) // 0 = now, 1 = leaves the bar
        const agentAge = (Math.sqrt(x * x + 0.002) - 0.045) / 0.88
        for (let i = 0; i < 3; i++) {
          const heard = micAge > 0 && micAge < 1
            ? between(mine[i], micAge * MIC.seconds / STEP + part) * smooth(0, 0.05, micAge) * (1 - smooth(0.6, 1, micAge)) : 0
          const said = agentAge < 1 ? between(its[i], Math.max(0, agentAge) * AGENT.seconds / STEP + part) * (1 - smooth(0.45, 1, agentAge)) : 0
          // The low part is the veil that shows outside the main contour.
          columns[c * 4 + i] = 255 * 0.92 * Math.tanh(Math.max(heard, said) * (i === 0 ? 0.9 : 1.1))
        }
      }
      const dpr = Math.min(devicePixelRatio, 2)
      const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr)
      if (!w || !h) return
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h }
      gl.viewport(0, 0, w, h)
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, COLUMNS, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, columns)
      gl.uniform2f(u.res, w, h)
      gl.uniform1f(u.dpr, dpr)
      gl.uniform1f(u.time, time)
      gl.uniform1f(u.glow, glow)
      gl.uniform1f(u.thinking, thinking)
      gl.uniform1f(u.think, think)
      gl.uniform1f(u.phase, phase)
      gl.uniform1f(u.ink, light.matches ? 0 : 1)
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4)
    }
    frame = requestAnimationFrame(draw)
    return () => {
      cancelAnimationFrame(frame)
      gl.deleteTexture(texture)
      gl.deleteBuffer(buffer)
      gl.deleteProgram(prog)
    }
  }, [])
  return <canvas ref={canvasRef} className="eu-voice-wave" aria-hidden />
}
