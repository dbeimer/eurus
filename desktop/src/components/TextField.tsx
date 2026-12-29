import { useEffect, useRef, useState } from 'react'

/** Text of a card: sent when the typing stops or the field is left. While it has the focus nothing
 *  replaces it. `line`: one line, Enter leaves it; `required`: left empty, it goes back to what it was. */
export default function TextField({ id, label, value, hint, line, required, inline, max = 4000, onType, onFlush }: {
  id?: string; label?: string; value: string; hint?: string; line?: boolean; required?: boolean; /** A blank inside a sentence. */ inline?: boolean; max?: number; onType: (text: string) => void; onFlush: () => void
}) {
  const [text, setText] = useState(value)
  const focused = useRef(false)
  const timer = useRef(0)
  useEffect(() => { if (!focused.current) setText(value) }, [value])
  useEffect(() => () => window.clearTimeout(timer.current), [])
  const Tag = (inline ? 'input' : 'textarea') as 'textarea' // an input takes the same, on one line
  return (
    <Tag id={id} aria-label={label} className={inline ? 'eu-blank' : 'eu-field'} rows={inline ? undefined : 1} maxLength={max} value={text} placeholder={hint}
      onFocus={() => { focused.current = true }}
      onKeyDown={(e) => { if (line && e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.blur() } }}
      onBlur={() => { focused.current = false; window.clearTimeout(timer.current); if (required && !text.trim()) setText(value); onFlush() }}
      onChange={(e) => {
        const typed = line ? e.target.value.replace(/\n/g, ' ') : e.target.value
        setText(typed)
        onType(required && !typed.trim() ? value : typed)
        window.clearTimeout(timer.current)
        timer.current = window.setTimeout(onFlush, 400)
      }} />
  )
}
