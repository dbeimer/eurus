// What sounds when, chosen in Ajustes → Sonidos and read each time one is about to play.

/** Eurus' own typing, or the name of a macOS sound (/System/Library/Sounds). */
export const TYPING = 'Teclado'
export const SYSTEM_SOUNDS = ['Basso', 'Blow', 'Bottle', 'Frog', 'Funk', 'Glass', 'Hero', 'Morse', 'Ping', 'Pop', 'Purr', 'Sosumi', 'Submarine', 'Tink']

export type SoundCase = 'thinking' | 'mic' | 'tools' | 'heard'
/** `pauseMedia`: the Mac's music or video stops while Eurus speaks; it does not depend on `on`. */
export type SoundPrefs = { on: boolean; pauseMedia: boolean } & Record<SoundCase, { on: boolean; sound: string }>

export const DEFAULT_SOUNDS: SoundPrefs = {
  on: true,
  pauseMedia: true,
  thinking: { on: true, sound: 'Pop' },
  mic: { on: true, sound: 'Submarine' },
  tools: { on: true, sound: TYPING },
  heard: { on: true, sound: 'Tink' }, // the shortest one (0.56 s)
}

/** The mic's and the heard one play once: the long typing is only for the waits, which loop. */
export const soundsFor = (c: SoundCase) => (c === 'mic' || c === 'heard' ? SYSTEM_SOUNDS : [TYPING, ...SYSTEM_SOUNDS])

/** Stored text as preferences; whatever is missing or unknown takes its default. */
export function parseSounds(raw: string | null): SoundPrefs {
  let saved: any = null
  try { saved = JSON.parse(raw ?? 'null') } catch { /* defaults */ }
  const one = (c: SoundCase) => ({
    on: saved?.[c]?.on !== false,
    sound: soundsFor(c).includes(saved?.[c]?.sound) ? saved[c].sound : DEFAULT_SOUNDS[c].sound,
  })
  return { on: saved?.on !== false, pauseMedia: saved?.pauseMedia !== false, thinking: one('thinking'), mic: one('mic'), tools: one('tools'), heard: one('heard') }
}

/** The sound to play in that case; null if it is off. */
export const soundOf = (prefs: SoundPrefs, c: SoundCase) => (prefs.on && prefs[c].on ? prefs[c].sound : null)

const KEY = 'eurus.sounds'
export const readSounds = () => parseSounds(localStorage.getItem(KEY))
export const saveSounds = (prefs: SoundPrefs) => localStorage.setItem(KEY, JSON.stringify(prefs))
