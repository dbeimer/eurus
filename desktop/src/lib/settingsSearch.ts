// Search in Ajustes: one box filters the Eurus settings and the tabs on the side.
import { plain } from './openMatches.ts'

/** Every word of `query` is somewhere in `texts`, without accents or capitals. */
export function matches(query: string, ...texts: string[]): boolean {
  const hay = plain(texts.join(' '))
  return plain(query).split(/\s+/).every((word) => hay.includes(word))
}

// What people call what each tab holds, beyond its name.
export const TAB_WORDS: Record<string, string> = {
  eurus: 'atajos teclado voz interruptores modo código',
  memory: 'recuerdos notas obsidian bóveda proyectos índice',
  agents: 'perfiles acp claude codex programar',
  mcp: 'servidores herramientas tools oauth conectar iniciar sesión',
  store: 'instalar servidores buscar registro',
  voice: 'livekit servidor sala llamada agente de voz red',
  sounds: 'sonido audio avisos volumen tonos',
  appearance: 'tema color fondo material oscuro claro transparencia',
  updates: 'actualizar versión novedades',
}

/** The tabs a search leaves in the side navigation; all of them without one. `also` adds the
 *  tabs whose content matched by other means (the Eurus settings, searched field by field). */
export function tabsFor<K extends string>(query: string, tabs: readonly (readonly [K, string])[], also: K[] = []): K[] {
  return tabs
    .filter(([key, label]) => !query.trim() || also.includes(key) || matches(query, label, TAB_WORDS[key] ?? ''))
    .map(([key]) => key)
}
