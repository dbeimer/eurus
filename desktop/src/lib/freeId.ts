export function freeId(base: string, isTaken: (id: string) => boolean): string {
  let id = base
  for (let n = 2; isTaken(id); n++) id = `${base}-${n}`
  return id
}
