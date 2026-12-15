import { useRef, useMemo } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import type { AssistantState } from '../types/api'
import { useTheme } from '../hooks/useTheme'
import { contextParticles } from '../lib/contextFill'

export type VoiceAgentState =
  | 'disconnected' | 'connecting' | 'pre-connect-buffering'
  | 'failed' | 'initializing' | 'idle' | 'listening' | 'thinking' | 'speaking'
  | null

// Brightness per voice state (0–1), applied to white or black base
const VOICE_BRIGHTNESS: Record<string, number> = {
  connecting:              0.5,
  'pre-connect-buffering': 0.5,
  initializing:            0.65,
  idle:                    0.75,
  listening:               0.85,
  thinking:                0.90,
  speaking:                1.0,
}

const CUBE_SIZE = 40
const INNER_PARTICLES = 80
// Extra particles drawn as a prefix according to the context-window fraction: a fixed pool that
// shares the physics below, so raising the fraction only reveals the next ones in place.
const CONTEXT_PARTICLES = 160
// ponytail: visual knob, tune by eye; 1 = same size as the base particles.
const CONTEXT_SIZE_SCALE = 1.6
const TOTAL_PARTICLES = INNER_PARTICLES + CONTEXT_PARTICLES
const HALF = CUBE_SIZE / 2

export const keyImpulseRef = { energy: 0, spike: 0, angle: 0 }
// `asleep`: Eurus waits for its name (agent attribute `eurus.listening`); the cube dims.
export const voiceDataRef: { state: string | null; volume: number; userMicOn: boolean; context: number; asleep: boolean } = { state: null, volume: 0, userMicOn: false, context: 0, asleep: false }
const ASLEEP_DIM = 0.35

const TILT_X = Math.PI / 4
const TILT_Z = Math.atan(1 / Math.SQRT2)

function CubeSystem({ assistantState, dark }: {
  assistantState: AssistantState
  dark: boolean
}) {
  const spinRef    = useRef<THREE.Group>(null)
  const scaleRef   = useRef<THREE.Group>(null)
  const facesRef   = useRef<THREE.Mesh>(null)
  const particlesRef = useRef<THREE.Points>(null)
  const tRef = useRef(0)
  const contextShownRef = useRef(0)  // eased toward voiceDataRef.context
  const stateRef = useRef(assistantState)
  stateRef.current = assistantState

  // ── Geometry ────────────────────────────────────────────────────
  const edgesGeo = useMemo(() => new THREE.EdgesGeometry(new THREE.BoxGeometry(CUBE_SIZE, CUBE_SIZE, CUBE_SIZE)), [])
  const edgesMat = useMemo(() => new THREE.LineBasicMaterial({ transparent: true, opacity: 0.6 }), [])
  const facesGeo = useMemo(() => new THREE.BoxGeometry(CUBE_SIZE, CUBE_SIZE, CUBE_SIZE), [])
  const facesMat = useMemo(() => new THREE.ShaderMaterial({
    uniforms: {
      uColor:     { value: new THREE.Vector3(1, 0.95, 0.85) },
      uIntensity: { value: 0.18 },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      uniform vec3 uColor; uniform float uIntensity;
      varying vec2 vUv;
      void main() {
        vec2 d = abs(vUv - 0.5) * 2.0;      // 0 at center, 1 at face edge
        float edge = max(d.x, d.y);          // square distance — stays rectangular
        float rim  = smoothstep(0.55, 1.0, edge);   // bright near perimeter
        float fill = 1.0 - smoothstep(0.0, 1.0, edge * 0.8); // faint inner fill
        float alpha = (fill * 0.25 + rim * 0.75) * uIntensity;
        gl_FragColor = vec4(uColor, clamp(alpha, 0.0, 1.0));
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  }), [])
  // ── Particles ───────────────────────────────────────────────────
  const pCpu = useMemo(() => {
    const pos   = new Float32Array(TOTAL_PARTICLES * 3)
    const vel   = new Float32Array(TOTAL_PARTICLES * 3)
    const sz    = new Float32Array(TOTAL_PARTICLES)
    const op    = new Float32Array(TOTAL_PARTICLES)
    const phase = new Float32Array(TOTAL_PARTICLES)
    for (let i = 0; i < TOTAL_PARTICLES; i++) {
      pos[i * 3]     = (Math.random() - 0.5) * CUBE_SIZE * 0.6
      pos[i * 3 + 1] = (Math.random() - 0.5) * CUBE_SIZE * 0.6
      pos[i * 3 + 2] = (Math.random() - 0.5) * CUBE_SIZE * 0.6
      sz[i]    = 1.5 + Math.random() * 2.5
      phase[i] = Math.random() * Math.PI * 2
    }
    return { pos, vel, sz, op, phase }
  }, [])

  const pGeo = useMemo(() => {
    const g = new THREE.BufferGeometry()
    g.setAttribute('position', new THREE.BufferAttribute(pCpu.pos, 3))
    g.setAttribute('aSize',    new THREE.BufferAttribute(pCpu.sz, 1))
    g.setAttribute('aOpacity', new THREE.BufferAttribute(pCpu.op, 1))
    g.setDrawRange(0, INNER_PARTICLES)
    return g
  }, [pCpu])

  const pMat = useMemo(() => new THREE.ShaderMaterial({
    uniforms: {
      uColor:      { value: new THREE.Vector3(1, 0.95, 0.85) },
      uAlphaScale: { value: 1.0 },
    },
    vertexShader: `
      attribute float aSize; attribute float aOpacity; varying float vOp;
      void main() {
        vOp = aOpacity;
        gl_PointSize = aSize;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      uniform vec3 uColor; uniform float uAlphaScale; varying float vOp;
      void main() {
        float d = length(gl_PointCoord - 0.5);
        if (d > 0.5) discard;
        float a = smoothstep(0.5, 0.1, d) * vOp * uAlphaScale;
        gl_FragColor = vec4(uColor, clamp(a, 0.0, 1.0));
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  }), [])

  useFrame(() => {
    const T     = ++tRef.current
    const state = stateRef.current
    const vsRaw = voiceDataRef.state
    const vol   = voiceDataRef.volume
    // Mic on with Eurus in the room but idle between turns still looks like listening. While
    // Eurus isn't there yet (connecting, initializing, failed) the cube shows that state.
    const vs = (voiceDataRef.userMicOn && vsRaw === 'idle') ? 'listening' : vsRaw

    // ── Key impulse decay ──────────────────────────────────────────
    const keyEnergy = keyImpulseRef.energy
    const keySpike  = keyImpulseRef.spike
    if (keyEnergy > 0.001) keyImpulseRef.energy *= 0.97; else keyImpulseRef.energy = 0
    if (keySpike  > 0.001) keyImpulseRef.spike  *= 0.88; else keyImpulseRef.spike  = 0

    // ── Color ──────────────────────────────────────────────────────
    const brightness = vs && vs !== 'disconnected' ? (VOICE_BRIGHTNESS[vs] ?? 0.75) : 0.75
    const volBoost   = vs === 'speaking' ? 0.3 + vol * 0.7 : 1.0
    const edgeBright = brightness * volBoost

    const isVoiceActive = vs === 'listening' || vs === 'speaking' || vs === 'thinking'

    if (dark) {
      edgesMat.color.setRGB(edgeBright, edgeBright, edgeBright)
      facesMat.uniforms.uColor.value.set(brightness, brightness, brightness)
    } else {
      const d = 1.0 - brightness * 0.85
      const edgeVal = isVoiceActive ? 0.0 : 1.0 - edgeBright * 0.85
      edgesMat.color.setRGB(edgeVal, edgeVal, edgeVal)
      facesMat.uniforms.uColor.value.set(d, d, d)
    }
    if (dark) {
      pMat.uniforms.uColor.value.set(1.0, 1.0, 1.0)
      pMat.uniforms.uAlphaScale.value = 0.18
      pMat.blending = THREE.AdditiveBlending
    } else {
      pMat.uniforms.uColor.value.set(0.3, 0.3, 0.3)
      pMat.uniforms.uAlphaScale.value = 0.18   // very transparent individually → visible accumulation
      pMat.blending = THREE.NormalBlending
    }

    // ── Rotation — distinct per voice state ───────────────────────
    if (spinRef.current) {
      const sp = spinRef.current
      if (vs === 'speaking') {
        sp.rotation.y += 0.012 + vol * 0.02
        sp.rotation.x += Math.sin(T * 0.03) * 0.003
      } else if (vs === 'thinking') {
        sp.rotation.y += 0.015
        sp.rotation.z += Math.sin(T * 0.04) * 0.005  // wobble
      } else if (vs === 'listening') {
        sp.rotation.y += 0.005
        sp.rotation.x += Math.sin(T * 0.02) * 0.002  // gentle sway
      } else {
        const baseSpeed = state === 'working' ? 0.008 : state === 'listening' ? 0.005 : 0.003
        sp.rotation.y += baseSpeed + keyEnergy * 0.006
      }
    }

    // ── Scale — per state ─────────────────────────────────────────
    if (scaleRef.current) {
      const g = scaleRef.current
      const tapX = keySpike * Math.cos(keyImpulseRef.angle) * 0.12
      const tapY = keySpike * Math.sin(keyImpulseRef.angle) * 0.12

      if (vs === 'speaking') {
        // Volume-reactive pulse
        const target = 1.0 + vol * 0.35 + Math.sin(T * 0.06) * 0.04
        g.scale.x += (target - g.scale.x) * 0.15
        g.scale.y = g.scale.x
        g.scale.z = g.scale.x
      } else if (vs === 'thinking') {
        // Rapid nervous micro-scale
        const vib = 1 + Math.sin(T * 0.12) * 0.015 + Math.cos(T * 0.09) * 0.01
        g.scale.setScalar(vib)
      } else if (vs === 'listening') {
        // Slow breath with slight Y stretch
        const pulse = 1 + Math.sin(T * 0.025) * 0.05
        g.scale.setScalar(pulse)
      } else if (state === 'hearing') {
        const vStretch  = 1.06 + Math.sin(T * 0.012) * 0.04
        const hSqueeze  = 0.95 - Math.sin(T * 0.012) * 0.02
        g.scale.set(hSqueeze, vStretch, hSqueeze)
      } else if (state === 'working') {
        g.scale.setScalar(1 + Math.sin(T * 0.08) * 0.01)
      } else {
        const target = 1 + keyEnergy * 0.04
        g.scale.x += (target - g.scale.x) * 0.04
        g.scale.y = g.scale.x
        g.scale.z = g.scale.x
      }

      g.position.x += (tapX * 1.5 - g.position.x) * 0.12
      g.position.y += (tapY * 1.5 - g.position.y) * 0.12
    }

    // ── Edge opacity ───────────────────────────────────────────────
    const baseEdgeOp = vs === 'speaking' ? 0.9 + vol * 0.1
      : vs === 'thinking' ? 0.75
      : vs === 'listening' ? 0.65
      : state === 'working' ? 0.8 : state === 'listening' ? 0.7 : 0.5
    const dim = voiceDataRef.asleep ? ASLEEP_DIM : 1
    edgesMat.opacity = (baseEdgeOp + keyEnergy * 0.2 + Math.sin(T * 0.02) * 0.05) * dim
    const baseFaceIntensity = vs === 'speaking' ? 0.28 + vol * 0.18
      : vs === 'thinking' ? 0.40 + Math.abs(Math.sin(T * 0.07)) * 0.15
      : vs === 'listening' ? 0.32 + Math.sin(T * 0.018) * 0.08
      : 0.22 + keyEnergy * 0.12
    facesMat.uniforms.uIntensity.value = baseFaceIntensity * dim


    // ── Particles — behavior per voice state ───────────────────────
    const { pos, vel, sz, op, phase } = pCpu
    const margin = HALF * 0.88

    for (let i = 0; i < TOTAL_PARTICLES; i++) {
      const i3 = i * 3
      const px = pos[i3], py = pos[i3 + 1], pz = pos[i3 + 2]
      const dist = Math.sqrt(px * px + py * py + pz * pz) + 0.001

      if (vs === 'speaking') {
        // Explode outward with volume, then snap back
        const push = vol * 0.12
        vel[i3]     += (px / dist) * push + Math.sin(T * 0.04 + phase[i] * 3) * 0.008
        vel[i3 + 1] += (py / dist) * push + Math.cos(T * 0.05 + phase[i] * 2) * 0.008
        vel[i3 + 2] += (pz / dist) * push + Math.sin(T * 0.035 + phase[i] * 5) * 0.008
        // Stronger pull back to center to prevent escaping
        vel[i3]     -= px * (0.006 + vol * 0.002)
        vel[i3 + 1] -= py * (0.006 + vol * 0.002)
        vel[i3 + 2] -= pz * (0.006 + vol * 0.002)

      } else if (vs === 'thinking') {
        // Chaotic fast orbit — particles spin around center erratically
        const angle = Math.atan2(py, px)
        const orbitSpeed = 0.018 + Math.sin(phase[i] * 3 + T * 0.01) * 0.006
        vel[i3]     += Math.cos(angle + Math.PI / 2) * orbitSpeed + (Math.random() - 0.5) * 0.015
        vel[i3 + 1] += Math.sin(angle + Math.PI / 2) * orbitSpeed + (Math.random() - 0.5) * 0.015
        vel[i3 + 2] += Math.sin(T * 0.05 + phase[i]) * 0.008
        vel[i3]     -= px * 0.003
        vel[i3 + 1] -= py * 0.003
        vel[i3 + 2] -= pz * 0.003

      } else if (vs === 'listening') {
        // Slow, graceful orbit in XZ plane
        const angle = Math.atan2(pz, px)
        vel[i3]     += Math.cos(angle + Math.PI / 2) * 0.005
        vel[i3 + 2] += Math.sin(angle + Math.PI / 2) * 0.005
        vel[i3 + 1] += Math.sin(T * 0.006 + phase[i]) * 0.003
        vel[i3]     -= px * 0.003
        vel[i3 + 1] -= py * 0.004
        vel[i3 + 2] -= pz * 0.003

      } else {
        // Idle: gentle random drift with center gravity
        const driftSpeed = state === 'working' ? 0.012 : 0.005
        vel[i3]     += Math.sin(T * 0.003 + phase[i] * 5) * driftSpeed
        vel[i3 + 1] += Math.cos(T * 0.004 + phase[i] * 3) * driftSpeed
        vel[i3 + 2] += Math.sin(T * 0.0035 + phase[i] * 7) * driftSpeed
        const pull = 0.004 + keyEnergy * 0.003
        vel[i3]     -= px * pull
        vel[i3 + 1] -= py * pull
        vel[i3 + 2] -= pz * pull
      }

      // Damping
      const damp = vs === 'thinking' ? 0.93 : vs === 'speaking' ? 0.9 : 0.96
      vel[i3]     *= damp
      vel[i3 + 1] *= damp
      vel[i3 + 2] *= damp

      pos[i3]     += vel[i3]
      pos[i3 + 1] += vel[i3 + 1]
      pos[i3 + 2] += vel[i3 + 2]

      // Bounce
      for (let a = 0; a < 3; a++) {
        if (pos[i3 + a] >  margin) { pos[i3 + a] =  margin; vel[i3 + a] *= -0.5 }
        if (pos[i3 + a] < -margin) { pos[i3 + a] = -margin; vel[i3 + a] *= -0.5 }
      }

      // Size and opacity
      const proximity = 1 - Math.min(dist / HALF, 1)
      const speedMag  = Math.sqrt(vel[i3]**2 + vel[i3+1]**2 + vel[i3+2]**2)
      op[i] = vs === 'speaking'
        ? 0.5 + vol * 0.5 + proximity * 0.3
        : vs === 'thinking'
          ? 0.4 + speedMag * 8 + proximity * 0.3
          : 0.5 + proximity * 0.4 + keyEnergy * 0.2
      op[i] *= dim

      const targetSz = vs === 'speaking'
        ? 1.5 + vol * 5 + proximity * 1.5
        : vs === 'thinking'
          ? 1.2 + speedMag * 12
          : 2 + proximity * 2 + keyEnergy * 0.5
      // Context particles draw larger so the fill reads against the base cloud.
      const ctxScale = i >= INNER_PARTICLES ? CONTEXT_SIZE_SCALE : 1
      sz[i] += (Math.min(targetSz * ctxScale, 8 * ctxScale) - sz[i]) * 0.08
    }

    // ── Context fill: reveal a prefix of the pool, eased so turns don't jump ───
    contextShownRef.current += (voiceDataRef.context - contextShownRef.current) * 0.08
    pGeo.setDrawRange(0, INNER_PARTICLES + contextParticles(contextShownRef.current, CONTEXT_PARTICLES))

    if (particlesRef.current) {
      const g = particlesRef.current.geometry
      ;(g.getAttribute('position') as THREE.BufferAttribute).needsUpdate = true
      ;(g.getAttribute('aOpacity') as THREE.BufferAttribute).needsUpdate = true
      ;(g.getAttribute('aSize')    as THREE.BufferAttribute).needsUpdate = true
    }
  })

  return (
    <group ref={scaleRef}>
      <group rotation={[TILT_X, 0, TILT_Z]}>
        <group ref={spinRef}>
          <lineSegments geometry={edgesGeo} material={edgesMat} />
          <mesh         ref={facesRef}  geometry={facesGeo} material={facesMat} />
<points       ref={particlesRef} geometry={pGeo}  material={pMat}     />
        </group>
      </group>
    </group>
  )
}

// `zoom` scales the cube to its box: 1 fits ~120px (the cube swings out to ~90px while pulsing).
export default function CubeCanvas({ assistantState, zoom = 1 }: { assistantState: AssistantState; zoom?: number }) {
  const { isDark } = useTheme()
  return (
    <Canvas
      key={zoom} // camera props apply only when the canvas is created
      orthographic
      dpr={[1, 2]}
      // Layout size, not the transformed box: the shared cube is scaled by CSS (text mode, morph).
      resize={{ offsetSize: true }}
      gl={{ alpha: true, antialias: true, premultipliedAlpha: false }}
      camera={{ position: [0, 0, 100], zoom, near: 0.1, far: 1000 }}
      style={{ background: 'transparent', pointerEvents: 'none' }}
      onCreated={({ gl }) => gl.setClearColor(0x000000, 0)}
    >
      <CubeSystem assistantState={assistantState} dark={isDark} />
    </Canvas>
  )
}
