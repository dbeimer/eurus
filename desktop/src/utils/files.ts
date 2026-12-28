import type { Attachment, ImageAttachment } from '../types/acp'
import type { ContentBlock } from '../types/api'

export const IMAGE_MIMES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif']

/** A pasted file (no path on disk): only images are usable. */
export function fileToAttachment(file: File): Promise<Attachment | null> {
  if (!IMAGE_MIMES.includes(file.type)) return Promise.resolve(null)
  return new Promise((resolve) => {
    const reader = new FileReader()
    reader.onload = () => {
      const data = (reader.result as string).split(',')[1]
      resolve(data ? { name: file.name || 'imagen', data, mimeType: file.type } : null)
    }
    reader.onerror = () => resolve(null)
    reader.readAsDataURL(file)
  })
}

/**
 * For an ACP prompt, in the protocol's own file blocks (as Zed sends them): a dropped image is an
 * embedded `resource` (bytes + its `file://` uri) when the agent takes embedded context, else an
 * `image` block with that uri; other files are `resource_link`s the agent opens itself. A pasted
 * image has no file: plain `image`. Images go apart only for the user's bubble.
 */
export function splitAttachments(list: Attachment[], caps: { image?: boolean; embeddedContext?: boolean } | null): { images: ImageAttachment[]; blocks: ContentBlock[] } {
  const images: ImageAttachment[] = []
  const blocks: ContentBlock[] = []
  for (const a of list) {
    const uri = a.path ? `file://${a.path}` : undefined
    const isImage = !!(a.data && a.mimeType && caps?.image)
    if (isImage) images.push({ data: a.data!, mimeType: a.mimeType!, name: a.name })
    if (isImage && uri && caps?.embeddedContext) blocks.push({ type: 'resource', resource: { uri, mimeType: a.mimeType, blob: a.data } })
    else if (isImage) blocks.push({ type: 'image', data: a.data!, mimeType: a.mimeType!, ...(uri && { uri }) })
    else if (uri) blocks.push({ type: 'resource_link', uri, name: a.name, ...(a.mimeType && { mimeType: a.mimeType }) })
  }
  return { images, blocks }
}

