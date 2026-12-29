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
  source.connect(gain).connect(ac.destination)
  source.start()
  return () => {
    gain.gain.setTargetAtTime(0, ac.currentTime, FADE_S / 3)
    source.stop(ac.currentTime + FADE_S * 2)
  }
}

const failed = (err: unknown) => console.warn('[sounds]', err)

/** A reply is being said aloud: Eurus', the bridged session's (both are Eurus' voice) or that of
 *  the outside agent in the call. Nothing sounds over it. */
export const isSpeaking = (state: string, attributes?: Record<string, string>) =>
  state === 'speaking' || attributes?.['eurus.external.state'] === 'speaking'

/** Loops while an answer takes longer than a second; the case may change along the wait. */
export function useWaitingSound(wait: Exclude<SoundCase, 'mic'> | null) {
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
