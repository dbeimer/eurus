import { useEffect, useState } from 'react'

/** What an <img> can show of a path: http(s) and data URLs as they are; a local file comes from the
 *  backend as base64, since the webview cannot load file paths. `url` is null while it loads. */
export function useImageUrl(path: string) {
  const remote = /^(https?:|data:)/.test(path)
  const [url, setUrl] = useState<string | null>(remote ? path : null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (remote) { setUrl(path); return }
    let live = true
    window.eurus?.filesAttach([path]).then((r) => {
      const f = r?.[0] as { data?: string; mimeType?: string } | undefined
      if (!live) return
      if (f?.data) setUrl(`data:${f.mimeType || 'image/png'};base64,${f.data}`)
      else setFailed(true)
    }).catch(() => live && setFailed(true))
    return () => { live = false }
  }, [path, remote])
  return { url, remote, failed: failed || !path, fail: () => setFailed(true) }
}
