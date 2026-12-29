/** Opens a file of a card in its content window. False when it cannot be shown. */
export const openMedia = async (type: 'image', title: string, path: string) =>
  !!(await window.eurus?.contentShow({ type, title, path, source: { sourceType: 'panel', sourceId: 'card' } }).catch(() => null))
