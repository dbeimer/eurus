import { useEffect, useRef, useState } from 'react'
import typingUrl from '../assets/typing.m4a'
import { readSounds, soundOf, TYPING, type SoundCase } from '../lib/soundPrefs'

const DELAY_MS = 1000 // quick replies stay silent
const FADE_S = 0.15
const EVERY_S = 2.5 // a looped system sound: one each, silence between them
const SYSTEM_VOLUME = 0.6

// Web Audio, not <audio>: a media element would become the system's "now playing" and take the
// media keys and the AirPods press.
let ctx: AudioContext | null = null
// The waiting sound that loops now passes through here, so what is drawn while Eurus thinks
// follows the sound that is really playing, whichever it is.
let meter: AnalyserNode | null = null
let metered = 0 // loops playing through the meter
let samples: Float32Array<ArrayBuffer> | null = null

/** Peak of the waiting sound right now, 0 to 1; null when none is playing (sound off). */
export function waitingLevel(): number | null {
  if (!meter || metered === 0) return null
  samples ??= new Float32Array(meter.fftSize)
  meter.getFloatTimeDomainData(samples)
  let peak = 0
  for (const s of samples) peak = Math.max(peak, Math.abs(s))
  return Math.min(1, peak)
}

export const THINK_CHANNEL = 'eurus-think' // the level, for the windows that do not play it (halo)
const SOFT = 0.22 // sound off: the same effect, calm and steady
const SEND_MS = 50

let thinkNow = 0

/** The level that drives the thinking effect in this window: 0 when Eurus is not thinking. */
export const thinkingLevel = () => thinkNow

/** While Eurus thinks: the level of the thinking effect, an envelope that jumps with each peak
 *  of the sound and falls after it. This window reads it with `thinkingLevel`; the halo gets it
 *  through `THINK_CHANNEL`. */
export function useThinkingLevel(thinking: boolean) {
  useEffect(() => {
    const onLevel = (level: number) => { thinkNow = level }
    if (!thinking) { onLevel(0); return }
    // ponytail: BroadcastChannel between the app's windows; an app event if a webview misses it.
    const channel = new BroadcastChannel(THINK_CHANNEL)
    let frame = 0, level = SOFT, sent = 0
    const tick = (now: number) => {
      const peak = waitingLevel()
      // Before SYSTEM_VOLUME the peaks are near 1; after it, 0.6 at most: bring them back.
      level = peak === null ? level + (SOFT - level) * 0.05 : Math.max(Math.min(1, peak / 0.6), level * 0.9)
      onLevel(level)
      if (now - sent >= SEND_MS) { channel.postMessage(level); sent = now }
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => { cancelAnimationFrame(frame); channel.postMessage(null); channel.close(); onLevel(0) }
  }, [thinking]) // eslint-disable-line react-hooks/exhaustive-deps
}
const buffers = new Map<string, Promise<AudioBuffer>>()

/** The macOS sounds are read from the system: Apple's files are not ours to ship. */
async function load(ac: AudioContext, name: string, spaced: boolean) {
  const url = name === TYPING ? typingUrl : await window.eurus?.filesAudio(`/System/Library/Sounds/${name}.aiff`)
  if (!url) throw new Error(`system sound ${name} not readable`)
  const file = await ac.decodeAudioData(await (await fetch(url)).arrayBuffer())
  if (!spaced || EVERY_S <= file.duration) return file
  const padded = ac.createBuffer(file.numberOfChannels, EVERY_S * file.sampleRate, file.sampleRate)
  for (let c = 0; c < file.numberOfChannels; c++) padded.copyToChannel(file.getChannelData(c), c)
  return padded
}

/** Plays it and returns how to stop it. */
export async function playSound(name: string, loop = false) {
  const ac = (ctx ??= new AudioContext())
  const spaced = loop && name !== TYPING
  const key = `${name}:${spaced}`
  let buffer = buffers.get(key)
  if (!buffer) {
    buffer = load(ac, name, spaced)
    buffer.catch(() => buffers.delete(key))
    buffers.set(key, buffer)
  }
  const source = new AudioBufferSourceNode(ac, { buffer: await buffer, loop })
  await ac.resume()
  const gain = new GainNode(ac, { gain: name === TYPING ? 1 : SYSTEM_VOLUME })
  if (loop) {
    meter ??= new AnalyserNode(ac, { fftSize: 1024 })
    source.connect(gain).connect(meter).connect(ac.destination)
    metered++
  } else source.connect(gain).connect(ac.destination)
  source.start()
  return () => {
    gain.gain.setTargetAtTime(0, ac.currentTime, FADE_S / 3)
    source.stop(ac.currentTime + FADE_S * 2)
    if (loop) metered--
  }
}

const failed = (err: unknown) => console.warn('[sounds]', err)

/** A reply is being said aloud: Eurus', the bridged session's (both are Eurus' voice) or that of
 *  the outside agent in the call. Nothing sounds over it. */
export const isSpeaking = (state: string, attributes?: Record<string, string>) =>
  state === 'speaking' || attributes?.['eurus.external.state'] === 'speaking'

/** Loops while an answer takes longer than a second; the case may change along the wait. */
export function useWaitingSound(wait: Exclude<SoundCase, 'mic' | 'heard'> | null) {
  const waiting = wait !== null
  const [long, setLong] = useState(false)
  useEffect(() => {
    if (!waiting) return
    const timer = setTimeout(() => setLong(true), DELAY_MS)
    return () => { clearTimeout(timer); setLong(false) }
  }, [waiting])
  useEffect(() => {
    const sound = long && wait ? soundOf(readSounds(), wait) : null
    if (!sound) return
    let stopped = false
    let stop = () => {}
    playSound(sound, true).then((end) => { if (stopped) end(); else stop = end }).catch(failed)
    return () => { stopped = true; stop() }
  }, [long, wait])
}

/** Each time the mic goes from off to on (call, unmute, dictation), unless a reply is being said
 *  (`isSpeaking`). */
export function useMicOnSound(on: boolean, speaking: boolean) {
  const was = useRef(on)
  useEffect(() => {
    const sound = on && !was.current && !speaking ? soundOf(readSounds(), 'mic') : null
    if (sound) playSound(sound).catch(failed)
    was.current = on
  }, [on]) // eslint-disable-line react-hooks/exhaustive-deps
}

const RELEASE_MS = 2000 // between two sentences nothing comes back

/** What the Mac plays stops while a reply is being said in a call and comes back after. `busy`
 *  (thinking, at work) keeps it stopped between two parts of a reply, but never stops it. */
export function useMediaHold(active: boolean, speaking: boolean, busy: boolean) {
  const held = useRef(false)
  useEffect(() => {
    if (!active) return
    return () => { if (held.current) window.eurus?.setMediaHold(held.current = false) }
  }, [active])
  useEffect(() => {
    // Every time it starts to speak, held or not: the video may have been started since.
    if (active && speaking && readSounds().pauseMedia) window.eurus?.setMediaHold(held.current = true)
  }, [active, speaking])
  useEffect(() => {
    if (!active || speaking || busy || !held.current) return
    const timer = setTimeout(() => window.eurus?.setMediaHold(held.current = false), RELEASE_MS)
    return () => clearTimeout(timer)
  }, [active, speaking, busy])
}

const HEARD_MS = 250

/** Each time Eurus takes a turn of the user as heard (`eurus.turn` = `<n>:heard`; the dropped ones
 *  give no signal): a flash on the voice bar (`data-heard`, index.css) and, unless a reply is being
 *  said, a short sound. Not for the value found on joining a room that was already going. */
export function useHeardSignal(turn: string | undefined, speaking: boolean) {
  const was = useRef(turn)
  useEffect(() => {
    const fresh = turn !== was.current && (was.current !== undefined || turn?.startsWith('1:'))
    was.current = turn
    if (!fresh || !turn?.endsWith(':heard')) return
    const root = document.documentElement
    root.dataset.heard = ''
    const timer = setTimeout(() => delete root.dataset.heard, HEARD_MS)
    const sound = speaking ? null : soundOf(readSounds(), 'heard')
    if (sound) playSound(sound).catch(failed)
    return () => { clearTimeout(timer); delete root.dataset.heard }
  }, [turn]) // eslint-disable-line react-hooks/exhaustive-deps
}
