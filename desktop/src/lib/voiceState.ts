// What Eurus is up to, from the agent's state and its participant attributes.
import type { VoiceState } from '../types/api'

type Attributes = Record<string, string> | undefined

/** A tool running (`eurus.tool`), or the outside agent in the call working: it is doing, not only
 *  thinking. While that agent talks, it talks. */
export const isWorking = (attributes: Attributes) =>
  attributes?.['eurus.external.state'] === 'working' ||
  (!!attributes?.['eurus.tool'] && attributes['eurus.external.state'] !== 'speaking')

/** The one word the halo, the rim glow and the voice dock draw. Working wins over «speaking»:
 *  the agent stays there from its first sentence until the turn ends. */
export function voiceOf(connected: boolean, state: string, attributes: Attributes): VoiceState {
  if (!connected) return 'disconnected'
  if (isWorking(attributes)) return 'working'
  if (state === 'listening') {
    if (attributes?.['eurus.failed']) return 'failed' // the last turn got no reply
    return attributes?.['eurus.listening'] === 'asleep' ? 'asleep' : state // it hears only its name
  }
  return state === 'thinking' || state === 'speaking' ? state : 'idle'
}
