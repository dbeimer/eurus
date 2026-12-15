import type { ImageAttachment } from '../types/acp'
import { thumbSize } from './turnWindow'

/** Shrinks an image to a ≤512 px JPEG thumbnail; on any failure keeps the original. */
export async function thumbnail(img: ImageAttachment): Promise<ImageAttachment> {
  try {
    const bytes = Uint8Array.from(atob(img.data), (c) => c.charCodeAt(0))
    const bmp = await createImageBitmap(new Blob([bytes], { type: img.mimeType }))
    const { w, h } = thumbSize(bmp.width, bmp.height)
    const canvas = new OffscreenCanvas(w, h)
    canvas.getContext('2d')!.drawImage(bmp, 0, 0, w, h)
    bmp.close()
    const blob = await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.8 })
    const buf = new Uint8Array(await blob.arrayBuffer())
    let bin = ''
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000))
    return { data: btoa(bin), mimeType: 'image/jpeg' }
  } catch {
    return img
  }
}
