/** ¿Sigue la vista el final del chat? `fromEnd` es lo que falta por bajar. */
export function nextStuck(stuck: boolean, lastTop: number, top: number, fromEnd: number): boolean {
  if (fromEnd < 2) return true // en el final (también si el contenido encoge)
  if (top < lastTop) return false // subió
  return stuck || fromEnd < 40 // bajando: se vuelve a enganchar cerca del final
}
