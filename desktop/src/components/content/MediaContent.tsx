import { useEffect, useRef, useState } from 'react'
import type { CSSProperties, SyntheticEvent } from 'react'
import { Maximize, Pause, PictureInPicture2, Play, Volume2, VolumeX } from 'lucide-react'

interface MediaContentProps {
  kind: 'audio' | 'video'
  content: string
  mimeType?: string
  path?: string
  /** Asks the host window to fit the player (same idea as images sizing to the picture). */
  onSize?: (width: number, height: number) => void
}

const FALLBACK = { audio: 'audio/mpeg', video: 'video/mp4' }

const BARS = 64
const RATES = [1, 1.25, 1.5, 2, 0.75]
// ponytail: decoding expands the clip to raw PCM in memory, so clips over ~20 MB (as base64)
// get a plain progress bar; compute peaks in the main process if long clips need a waveform.
const WAVEFORM_MAX_CHARS = 28_000_000
const AUDIO_SIZE = [420, 230] as const
const VIDEO_MAX_SIDE = 640
// The video overlay sits on a dark gradient over the picture, whatever the theme.
const ON_VIDEO = {
  '--color-fg-icon': 'rgba(255,255,255,0.85)',
  '--color-fg-tertiary': 'rgba(255,255,255,0.85)',
  '--color-fg-dim': 'rgba(255,255,255,0.3)',
  '--color-surface-alt': 'rgba(255,255,255,0.12)',
} as CSSProperties

const fmt = (s: number) =>
  isFinite(s) ? `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}` : '–:––'

async function loadPeaks(src: string): Promise<number[]> {
  const buf = await (await fetch(src)).arrayBuffer()
  // Offline context: decodes without opening an audio output device.
  const samples = (await new OfflineAudioContext(1, 1, 44100).decodeAudioData(buf)).getChannelData(0)
  const size = Math.floor(samples.length / BARS)
  const stride = Math.max(1, Math.floor(size / 1000))
  const peaks = Array.from({ length: BARS }, (_, i) => {
    let max = 0
    for (let j = i * size; j < (i + 1) * size; j += stride) max = Math.max(max, Math.abs(samples[j]))
    return max
  })
  const top = Math.max(...peaks) || 1
  return peaks.map((p) => p / top)
}

const iconButton = {
  display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0,
  background: 'transparent', border: 'none', padding: 4, borderRadius: 6,
  color: 'var(--color-fg-icon)', cursor: 'pointer',
} as const

// Controls stay hidden until the pointer is over the player, like the image window's title.
const fade = (show: boolean) => ({
  opacity: show ? 1 : 0,
  transition: 'opacity 160ms ease',
  pointerEvents: show ? 'auto' : 'none',
} as const)

const timeText = {
  fontSize: 11, color: 'var(--color-fg-tertiary)', fontVariantNumeric: 'tabular-nums', flexShrink: 0,
} as const

/** Playback state mirrored from a media element; `bind` goes on the <audio>/<video>. */
function useMedia<T extends HTMLMediaElement>() {
  const ref = useRef<T>(null)
  const [playing, setPlaying] = useState(false)
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState(NaN)
  const [volume, setVolume] = useState(1)
  const [muted, setMuted] = useState(false)
  const [rate, setRate] = useState(1)

  return {
    ref, playing, time, duration, volume, muted, rate,
    toggle: () => { const el = ref.current; if (el) void (el.paused ? el.play() : el.pause()) },
    seek: (t: number) => { if (ref.current) ref.current.currentTime = t; setTime(t) },
    bind: {
      ref,
      // no autoplay: an open mic would transcribe the clip as the user's voice
      preload: 'metadata',
      onPlay: () => setPlaying(true),
      onPause: () => setPlaying(false),
      onTimeUpdate: (e: SyntheticEvent<HTMLMediaElement>) => setTime(e.currentTarget.currentTime),
      onDurationChange: (e: SyntheticEvent<HTMLMediaElement>) => setDuration(e.currentTarget.duration),
      onVolumeChange: (e: SyntheticEvent<HTMLMediaElement>) => {
        setVolume(e.currentTarget.volume)
        setMuted(e.currentTarget.muted)
      },
      onRateChange: (e: SyntheticEvent<HTMLMediaElement>) => setRate(e.currentTarget.playbackRate),
    },
  }
}

type Media = ReturnType<typeof useMedia<HTMLMediaElement>>

function PlayButton({ m, size }: { m: Media; size: number }) {
  const icon = Math.round(size * 0.42)
  return (
    <button
      onClick={m.toggle}
      aria-label={m.playing ? 'Pausar' : 'Reproducir'}
      title={m.playing ? 'Pausar' : 'Reproducir'}
      style={{
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        width: size, height: size, flexShrink: 0, borderRadius: '50%',
        background: 'var(--color-accent-bg)',
        border: '1px solid var(--color-accent-border)',
        color: 'var(--color-accent)', cursor: 'pointer',
      }}
    >
      {m.playing
        ? <Pause size={icon} fill="currentColor" strokeWidth={0} />
        : <Play size={icon} fill="currentColor" strokeWidth={0} style={{ marginLeft: size / 22 }} />}
    </button>
  )
}

/** Progress track (waveform when `peaks` is given) with an invisible native range on top. */
function SeekBar({ m, peaks, style }: { m: Media; peaks?: number[] | null; style?: CSSProperties }) {
  const [focused, setFocused] = useState(false)
  const seekable = isFinite(m.duration) && m.duration > 0
  const progress = seekable ? m.time / m.duration : 0

  return (
    <div style={{
      position: 'relative', height: peaks ? 48 : 16, borderRadius: 6,
      outline: focused ? '1px solid var(--color-accent-border-strong)' : 'none',
      outlineOffset: 4,
      ...style,
    }}>
      {peaks ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 2, height: '100%' }}>
          {peaks.map((p, i) => (
            <div key={i} style={{
              flex: 1, height: `${Math.max(6, p * 100)}%`, borderRadius: 2,
              background: (i + 0.5) / BARS <= progress ? 'var(--color-accent)' : 'var(--color-fg-dim)',
              transition: 'background 0.15s ease',
            }} />
          ))}
        </div>
      ) : (
        <div style={{
          position: 'absolute', left: 0, right: 0, top: 6, height: 4, borderRadius: 2,
          background: 'var(--color-fg-dim)', overflow: 'hidden',
        }}>
          <div style={{ width: `${progress * 100}%`, height: '100%', background: 'var(--color-accent)' }} />
        </div>
      )}
      {/* Invisible native range: click, drag and keyboard seeking for free. */}
      <input
        type="range"
        aria-label="Posición"
        min={0}
        max={seekable ? m.duration : 0}
        step="any"
        value={m.time}
        disabled={!seekable}
        onChange={(e) => m.seek(Number(e.target.value))}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        style={{
          position: 'absolute', inset: 0, width: '100%', height: '100%', margin: 0,
          opacity: 0, cursor: seekable ? 'pointer' : 'default',
        }}
      />
    </div>
  )
}

function VolumeAndRate({ m, sliderWidth }: { m: Media; sliderWidth: number }) {
  const silent = m.muted || m.volume === 0
  return (
    <>
      <button
        onClick={() => { if (m.ref.current) m.ref.current.muted = !m.ref.current.muted }}
        aria-label={silent ? 'Activar sonido' : 'Silenciar'}
        title={silent ? 'Activar sonido' : 'Silenciar'}
        style={iconButton}
      >
        {silent ? <VolumeX size={15} strokeWidth={1.5} /> : <Volume2 size={15} strokeWidth={1.5} />}
      </button>
      <input
        type="range"
        aria-label="Volumen"
        min={0}
        max={1}
        step={0.05}
        value={m.muted ? 0 : m.volume}
        onChange={(e) => {
          if (!m.ref.current) return
          m.ref.current.muted = false
          m.ref.current.volume = Number(e.target.value)
        }}
        style={{
          width: sliderWidth, height: 4, flexShrink: 0,
          accentColor: 'var(--color-accent)', cursor: 'pointer',
        }}
      />
      <button
        onClick={() => {
          if (m.ref.current) {
            m.ref.current.playbackRate = RATES[(RATES.indexOf(m.rate) + 1) % RATES.length]
          }
        }}
        aria-label="Velocidad de reproducción"
        title="Velocidad de reproducción"
        style={{
          ...iconButton, padding: '2px 8px', fontSize: 11,
          fontVariantNumeric: 'tabular-nums',
          background: 'var(--color-surface-alt)',
          color: m.rate === 1 ? 'var(--color-fg-tertiary)' : 'var(--color-accent)',
        }}
      >
        {m.rate}×
      </button>
    </>
  )
}

function AudioPlayer({ src, name, onSize }: { src: string; name?: string; onSize?: MediaContentProps['onSize'] }) {
  const m = useMedia<HTMLAudioElement>()
  const [peaks, setPeaks] = useState<number[] | null>(null)

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { onSize?.(...AUDIO_SIZE) }, [])
  const [hover, setHover] = useState(false)

  useEffect(() => {
    setPeaks(null)
    if (src.length > WAVEFORM_MAX_CHARS) return
    let live = true
    loadPeaks(src).then((p) => { if (live) setPeaks(p) }).catch(() => {})
    return () => { live = false }
  }, [src])

  return (
    <div
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        height: '100%', padding: 20,
      }}
    >
      <audio {...m.bind} src={src} />
      <div style={{
        display: 'flex', flexDirection: 'column', gap: 16,
        width: '100%', maxWidth: 440,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, ...fade(hover) }}>
          <PlayButton m={m} size={44} />
          <div style={{ minWidth: 0, flex: 1 }}>
            <div style={{
              fontSize: 13, fontWeight: 600, color: 'var(--color-fg)',
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {name || 'Audio'}
            </div>
            <div style={{ ...timeText, marginTop: 2 }}>{fmt(m.time)} / {fmt(m.duration)}</div>
          </div>
        </div>
        <SeekBar m={m} peaks={peaks} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, ...fade(hover) }}>
          <VolumeAndRate m={m} sliderWidth={84} />
        </div>
      </div>
    </div>
  )
}

function VideoPlayer({ src, path, onSize }: Pick<MediaContentProps, 'path' | 'onSize'> & { src: string }) {
  const m = useMedia<HTMLVideoElement>()
  const frame = useRef<HTMLDivElement>(null)
  const [hover, setHover] = useState(false)
  const [isFullscreen, setIsFullscreen] = useState(false)
  useEffect(() => {
    const sync = () => setIsFullscreen(!!document.fullscreenElement)
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  // Fullscreen the whole frame, not the <video>, so these controls stay visible.
  const fullscreen = () =>
    void (document.fullscreenElement ? document.exitFullscreen() : frame.current?.requestFullscreen())

  return (
    <div
      ref={frame}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{ position: 'relative', width: '100%', height: '100%' }}
    >
      <video
        {...m.bind}
        src={src}
        onClick={m.toggle}
        onDoubleClick={fullscreen}
        onLoadedMetadata={(e) => {
          const { videoWidth: w, videoHeight: h } = e.currentTarget
          const k = Math.min(1, VIDEO_MAX_SIDE / Math.max(w, h))
          if (w && h) onSize?.(w * k, h * k)
        }}
        style={{
          width: '100%', height: '100%', display: 'block', cursor: 'pointer',
          // The window takes the clip's shape, so `cover` fills it edge to edge; a hand-resized
          // window crops instead of showing bars. Fullscreen shows the whole frame.
          objectFit: isFullscreen ? 'contain' : 'cover',
        }}
      />
      {/* Controls overlay: like the image window's title, it only shows on hover. */}
      <div style={{
        ...ON_VIDEO,
        position: 'absolute', bottom: 0, left: 0, right: 0,
        padding: '28px 12px 8px',
        background: 'linear-gradient(to top, rgba(0,0,0,0.7), rgba(0,0,0,0))',
        ...fade(hover),
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <PlayButton m={m} size={30} />
          <span style={timeText}>{fmt(m.time)}</span>
          <SeekBar m={m} style={{ flex: 1, minWidth: 40 }} />
          <span style={timeText}>{fmt(m.duration)}</span>
          <VolumeAndRate m={m} sliderWidth={56} />
          <button
            onClick={() => void m.ref.current?.requestPictureInPicture().catch(() => {})}
            aria-label="Imagen en imagen"
            title="Imagen en imagen"
            style={iconButton}
          >
            <PictureInPicture2 size={15} strokeWidth={1.5} />
          </button>
          <button onClick={fullscreen} aria-label="Pantalla completa" title="Pantalla completa" style={iconButton}>
            <Maximize size={15} strokeWidth={1.5} />
          </button>
        </div>
        {path && (
          <div style={{
            marginTop: 4, fontSize: 10, color: 'rgba(255,255,255,0.85)',
            textShadow: '0 1px 2px rgba(0,0,0,0.4)',
            overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          }}>
            {path}
          </div>
        )}
      </div>
    </div>
  )
}

export default function MediaContent({ kind, content, mimeType, path, onSize }: MediaContentProps) {
  // Chromium won't play a data URL labelled video/quicktime, but decodes the usual
  // .mov (H.264/HEVC + AAC) fine when it is labelled as MP4.
  const src = (/^(data:|https?:)/.test(content)
    ? content
    : `data:${mimeType || FALLBACK[kind]};base64,${content}`
  ).replace(/^data:video\/quicktime/, 'data:video/mp4')

  return kind === 'audio'
    ? <AudioPlayer src={src} name={path?.split('/').pop()} onSize={onSize} />
    : <VideoPlayer src={src} path={path} onSize={onSize} />
}
