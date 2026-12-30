type Keys = Pick<KeyboardEvent, 'code' | 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey'>

const MODIFIERS = [['ctrlKey', 'Control', '⌃'], ['altKey', 'Alt', '⌥'], ['shiftKey', 'Shift', '⇧'], ['metaKey', 'Command', '⌘']] as const
const NAMES: Record<string, string> = { CommandOrControl: '⌘', Space: 'Espacio', ArrowUp: '↑', ArrowDown: '↓', ArrowLeft: '←', ArrowRight: '→' }
const FUNCTION_KEY = /^F\d{1,2}$/

/** The combination being pressed; null while only modifiers are down. A combination other apps
 *  need to write or to copy and paste is refused: the bar would take it from all of them. */
export function recorded(e: Keys): { accel: string } | { refused: string } | null {
  if (/^(Meta|Control|Alt|Shift)(Left|Right)$|^(Fn|CapsLock)$/.test(e.code) || !e.code) return null
  const held = MODIFIERS.filter(([down]) => e[down])
  const strong = held.some(([, name]) => name !== 'Shift')
  if (!FUNCTION_KEY.test(e.code) && !(strong && (e.code === 'Space' || held.length > 1)))
    return { refused: 'Usa dos teclas como ⌃ ⌥ ⇧ ⌘ más otra, o una de ellas con Espacio.' }
  return { accel: [...held.map(([, name]) => name), e.code].join('+') }
}

export const shortcutLabel = (accel: string) => accel.split('+')
  .map((key) => NAMES[key] ?? MODIFIERS.find(([, name]) => name === key)?.[2] ?? key.replace(/^(Key|Digit)/, '')).join(' ')
