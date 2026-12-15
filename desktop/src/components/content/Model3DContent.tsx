import { useState, useEffect, useRef, useCallback } from 'react'
import { Canvas, useThree, useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'

interface Model3DContentProps {
  content: string
  path?: string
  mimeType?: string
}

type LoadState =
  | { status: 'loading' }
  | { status: 'ready'; scene: THREE.Group }
  | { status: 'error'; message: string }

function detectFormat(path?: string, mimeType?: string): 'gltf' | 'glb' | 'obj' | 'unknown' {
  if (mimeType) {
    if (mimeType.includes('gltf-binary') || mimeType.includes('glb')) return 'glb'
    if (mimeType.includes('gltf')) return 'gltf'
    if (mimeType.includes('obj')) return 'obj'
  }
  if (path) {
    const ext = path.split('.').pop()?.toLowerCase()
    if (ext === 'glb') return 'glb'
    if (ext === 'gltf') return 'gltf'
    if (ext === 'obj') return 'obj'
  }
  return 'unknown'
}

function base64ToArrayBuffer(base64: string): ArrayBuffer {
  const binary = atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i)
  }
  return bytes.buffer
}

function Controls() {
  const { camera, gl } = useThree()
  const controlsRef = useRef<OrbitControls | null>(null)

  useEffect(() => {
    const controls = new OrbitControls(camera, gl.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.1
    controls.rotateSpeed = 0.8
    controls.zoomSpeed = 1.2
    controls.panSpeed = 0.8
    controlsRef.current = controls

    return () => {
      controls.dispose()
    }
  }, [camera, gl])

  useFrame(() => {
    controlsRef.current?.update()
  })

  return null
}

function Scene({ scene }: { scene: THREE.Group }) {
  const { camera } = useThree()
  const gridRef = useRef<THREE.GridHelper>(null)

  useEffect(() => {
    const box = new THREE.Box3().setFromObject(scene)
    const center = box.getCenter(new THREE.Vector3())
    const size = box.getSize(new THREE.Vector3())

    // Center the model at origin
    scene.position.sub(center)

    // Position camera to fit the model
    const maxDim = Math.max(size.x, size.y, size.z)
    const distance = maxDim * 2
    if (camera instanceof THREE.PerspectiveCamera) {
      camera.position.set(distance * 0.8, distance * 0.6, distance * 0.8)
      camera.near = distance * 0.01
      camera.far = distance * 20
      camera.updateProjectionMatrix()
    }
    camera.lookAt(0, 0, 0)

    // Scale grid to model footprint
    const gridSize = Math.max(size.x, size.z) * 3
    if (gridRef.current) {
      gridRef.current.scale.setScalar(gridSize / 10)
    }
  }, [scene, camera])

  return (
    <group>
      <primitive object={scene} />
      <gridHelper ref={gridRef} args={[10, 20, 0x888888, 0x888888]}>
        <meshBasicMaterial attach="material" color="#888888" opacity={0.15} transparent />
      </gridHelper>
    </group>
  )
}

export default function Model3DContent({ content, path, mimeType }: Model3DContentProps) {
  const [loadState, setLoadState] = useState<LoadState>({ status: 'loading' })

  const loadModel = useCallback(() => {
    const format = detectFormat(path, mimeType)

    if (format === 'obj') {
      setLoadState({ status: 'error', message: 'OBJ format is not yet supported' })
      return
    }

    if (format !== 'gltf' && format !== 'glb' && format !== 'unknown') {
      setLoadState({ status: 'error', message: `Unsupported format: ${format}` })
      return
    }

    try {
      const buffer = base64ToArrayBuffer(content)
      const loader = new GLTFLoader()

      loader.parse(
        buffer,
        '',
        (gltf) => {
          setLoadState({ status: 'ready', scene: gltf.scene })
        },
        (error) => {
          setLoadState({
            status: 'error',
            message: error instanceof Error ? error.message : 'Failed to parse model',
          })
        }
      )
    } catch (err) {
      setLoadState({
        status: 'error',
        message: err instanceof Error ? err.message : 'Failed to decode model data',
      })
    }
  }, [content, path, mimeType])

  useEffect(() => {
    setLoadState({ status: 'loading' })
    loadModel()
  }, [loadModel])

  if (loadState.status === 'loading') {
    return (
      <div
        style={{
          width: '100%',
          height: '100%',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          flexDirection: 'column',
          gap: 8,
        }}
      >
        <div
          style={{
            width: 24,
            height: 24,
            border: '2px solid var(--color-border, #555)',
            borderTopColor: 'var(--color-fg-muted, #aaa)',
            borderRadius: '50%',
            animation: 'model3d-spin 0.8s linear infinite',
          }}
        />
        <span style={{ color: 'var(--color-fg-muted, #aaa)', fontSize: 12 }}>
          Loading model...
        </span>
        <style>{`@keyframes model3d-spin { to { transform: rotate(360deg); } }`}</style>
      </div>
    )
  }

  if (loadState.status === 'error') {
    return (
      <div
        style={{
          width: '100%',
          height: '100%',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          flexDirection: 'column',
          gap: 8,
          padding: 24,
        }}
      >
        <span style={{ color: 'var(--color-fg-muted, #aaa)', fontSize: 13 }}>
          Failed to load model
        </span>
        <span
          style={{
            color: 'var(--color-fg-muted, #888)',
            fontSize: 11,
            textAlign: 'center',
            maxWidth: 300,
            opacity: 0.7,
          }}
        >
          {loadState.message}
        </span>
      </div>
    )
  }

  return (
    <Canvas
      dpr={[1, 2]}
      gl={{ alpha: true, antialias: true, premultipliedAlpha: false }}
      camera={{ position: [3, 2, 3], fov: 50, near: 0.01, far: 10000 }}
      style={{ width: '100%', height: '100%', background: 'transparent' }}
      onCreated={({ gl }) => gl.setClearColor(0x000000, 0)}
    >
      <ambientLight intensity={0.6} />
      <directionalLight position={[5, 8, 5]} intensity={1.0} />
      <directionalLight position={[-3, 4, -3]} intensity={0.3} />
      <Scene scene={loadState.scene} />
      <Controls />
    </Canvas>
  )
}
