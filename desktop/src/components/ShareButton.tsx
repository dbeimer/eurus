import { Share } from 'lucide-react'

interface ShareButtonProps {
  /** data: or http(s) URLs of the images to share. */
  images: string[]
  /** File name for a single image; without one it is «imagen». */
  name?: string
}

async function toFile(src: string, name: string): Promise<File> {
  const blob = await (await fetch(src)).blob()
  const ext = blob.type.split('/')[1]?.split('+')[0].replace('jpeg', 'jpg') || 'png'
  return new File([blob], /\.\w+$/.test(name) ? name : `${name}.${ext}`, { type: blob.type })
}

/** The system's share sheet (AirDrop, Mail, Messages…) with the images as files. */
export default function ShareButton({ images, name = 'imagen' }: ShareButtonProps) {
  if (!navigator.share || images.length === 0) return null

  const share = async () => {
    try {
      const files = await Promise.all(images.map((src, i) => toFile(src, images.length > 1 ? `imagen-${i + 1}` : name)))
      await navigator.share({ files })
    } catch (e) {
      if ((e as Error).name === 'AbortError') return // closed without choosing
      // A remote image whose server does not let us read it: share its link.
      if (images.length === 1 && images[0].startsWith('http')) await navigator.share({ url: images[0] }).catch(() => {})
      else console.error('[share]', e)
    }
  }

  return (
    <button
      onClick={(e) => { e.stopPropagation(); void share() }}
      onPointerDown={(e) => e.stopPropagation()}
      title={images.length > 1 ? `Compartir las ${images.length} imágenes` : 'Compartir'}
      style={{
        display: 'flex', padding: 3, border: 'none', cursor: 'pointer', color: '#fff', background: 'transparent',
      }}
    >
      <Share size={14} strokeWidth={1.5} />
    </button>
  )
}
