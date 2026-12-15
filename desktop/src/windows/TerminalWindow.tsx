import React, { useEffect, useRef } from 'react'
import { Channel, invoke } from '@tauri-apps/api/core'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { EuCard } from '../components/EuWindow'
import { useNativeDrag } from '../hooks/useNativeDrag'

// The PTY lives in Rust (app/terminal.rs); this window is just a viewer: output arrives as raw
// bytes on its own channel (`terminal_attach`), keyboard and size go through window.eurus.
// Same glass card as every other window (components/EuWindow), without a header: a thin strip
// on top drags the window and keeps clear of the native lights. xterm paints no background of its
// own (index.css `.eu-terminal`), so the glass shows through.
const css = (name: string, fallback: string) =>
  getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback

const TerminalWindow: React.FC<{ id: string }> = ({ id }) => {
  const host = useRef<HTMLDivElement>(null)
  const drag = useNativeDrag()

  useEffect(() => {
    const term = new Terminal({
      allowTransparency: true,
      cursorBlink: true,
      fontFamily: 'ui-monospace, "SF Mono", Monaco, "Cascadia Code", Menlo, monospace',
      fontSize: 12.5,
      lineHeight: 1.2,
      scrollback: 5000,
      theme: {
        background: '#00000000',
        foreground: css('--color-fg', 'rgba(255,255,255,0.85)'),
        cursor: css('--color-accent', 'rgba(96,165,250,0.9)'),
        selectionBackground: css('--color-accent-bg', 'rgba(96,165,250,0.25)'),
      },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(host.current!)
    fit.fit()

    const onData = new Channel<ArrayBuffer | number[]>()
    onData.onmessage = (m) => term.write(new Uint8Array(m))
    invoke('terminal_attach', { id, onData })
      .then(() => window.eurus?.terminalResize(id, term.cols, term.rows))
      .catch((e) => term.write(`\r\n${e}\r\n`))

    const input = term.onData((d) => window.eurus?.terminalInput(id, d).catch(() => {}))
    const ro = new ResizeObserver(() => {
      fit.fit()
      window.eurus?.terminalResize(id, term.cols, term.rows).catch(() => {})
    })
    ro.observe(host.current!)
    // One PTY, one size: the screen used last wins (another viewer, e.g. the iPhone, may have
    // resized it). Focusing this window takes the size back.
    const reclaim = () => window.eurus?.terminalResize(id, term.cols, term.rows).catch(() => {})
    window.addEventListener('focus', reclaim)
    term.focus()
    return () => { window.removeEventListener('focus', reclaim); ro.disconnect(); input.dispose(); term.dispose() }
  }, [id])

  return (
    <EuCard>
      <div {...drag} style={{ height: 'var(--eu-titlebar)', flexShrink: 0, cursor: 'grab' }} />
      <div className="eu-terminal" style={{ flex: 1, minHeight: 0, position: 'relative' }}>
        <div ref={host} style={{ position: 'absolute', inset: 0, padding: '0 10px 8px', boxSizing: 'border-box' }} />
      </div>
    </EuCard>
  )
}

export default TerminalWindow
