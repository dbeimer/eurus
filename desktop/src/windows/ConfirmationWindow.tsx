import { useEffect, useState } from 'react'
import { ShieldAlert, Mic, Download } from 'lucide-react'
import { useConfirmationQueue, type ActiveConfirmation } from '../hooks/useConfirmationQueue'
import type { ConfirmationRequestDetails } from '../types/api'
import { EuCard, EuHeader } from '../components/EuWindow'

function DetailsBlock({ details }: { details: ConfirmationRequestDetails }) {
  const rawInputPreview = (() => {
    if (details.rawInput == null) return null
    try {
      const str = typeof details.rawInput === 'string'
        ? details.rawInput
        : JSON.stringify(details.rawInput, null, 2)
      return str.length > 400 ? str.slice(0, 400) + '…' : str
    } catch {
      return null
    }
  })()
  return (
    <div
      style={{
        background: 'var(--color-edge-faint)',
        border: '1px solid var(--color-edge-soft)',
        borderRadius: '8px',
        padding: '8px 10px',
        display: 'flex',
        flexDirection: 'column',
        gap: '6px',
        fontSize: '11px',
        color: 'var(--color-fg-2)',
      }}
    >
      {details.title ? (
        <div
          style={{
            fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
            wordBreak: 'break-word',
            color: 'var(--color-fg)',
          }}
        >
          {details.title}
        </div>
      ) : null}
      {details.kind ? (
        <div style={{ color: 'var(--color-fg-tertiary)' }}>
          <span style={{ opacity: 0.7 }}>Tipo:</span> {details.kind}
        </div>
      ) : null}
      {details.locations && details.locations.length > 0 ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
          <span style={{ color: 'var(--color-fg-tertiary)', opacity: 0.7 }}>Archivos:</span>
          {details.locations.map((loc, i) => (
            <div
              key={i}
              style={{
                fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
                color: 'var(--color-fg-tertiary)',
                wordBreak: 'break-all',
              }}
            >
              {loc.path}{loc.line != null ? `:${loc.line}` : ''}
            </div>
          ))}
        </div>
      ) : null}
      {rawInputPreview ? (
        <pre
          style={{
            margin: 0,
            padding: '6px 8px',
            background: 'var(--color-surface)',
            borderRadius: '4px',
            color: 'var(--color-fg-tertiary)',
            fontSize: '10.5px',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            maxHeight: '160px',
            overflow: 'auto',
          }}
        >
          {rawInputPreview}
        </pre>
      ) : null}
    </div>
  )
}

function VoiceCountdown({
  timeoutMs,
  questionReady,
}: {
  timeoutMs: number
  questionReady: boolean
}) {
  const [elapsed, setElapsed] = useState(0)

  useEffect(() => {
    if (!questionReady) return
    const startedAt = performance.now()
    const id = window.setInterval(() => {
      setElapsed(Math.min(timeoutMs, performance.now() - startedAt))
    }, 100)
    return () => window.clearInterval(id)
  }, [timeoutMs, questionReady])

  const remainingMs = Math.max(0, timeoutMs - elapsed)
  const remainingSec = Math.ceil(remainingMs / 1000)
  const progress = Math.min(1, elapsed / timeoutMs)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
        <Mic
          size={12}
          strokeWidth={1.5}
          style={{
            color: 'var(--color-orange)',
            animation: 'confirmation-voice-pulse 1.6s ease-in-out infinite',
            flexShrink: 0,
          }}
        />
        {questionReady ? (
          <span
            style={{
              marginLeft: 'auto',
              fontSize: '11px',
              color: 'var(--color-fg-tertiary)',
              fontVariantNumeric: 'tabular-nums',
            }}
          >
            {remainingSec}s
          </span>
        ) : (
          <span style={{ fontSize: '11px', color: 'var(--color-fg-tertiary)' }}>
            El asistente está preguntando…
          </span>
        )}
      </div>

      {questionReady ? (
        <div
          style={{
            height: '2px',
            width: '100%',
            borderRadius: '999px',
            background: 'var(--color-edge-soft)',
            overflow: 'hidden',
          }}
          aria-label="Tiempo restante"
        >
          <div
            style={{
              height: '100%',
              width: `${(1 - progress) * 100}%`,
              background: 'var(--color-orange)',
              transition: 'width 100ms linear',
            }}
          />
        </div>
      ) : null}

      <style>{`
        @keyframes confirmation-voice-pulse {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.5; }
        }
      `}</style>
    </div>
  )
}

function ConfirmationCard({ active, onRespond }: { active: ActiveConfirmation; onRespond: (id: string | null) => void }) {
  const [showDetails, setShowDetails] = useState(false)
  const { request, index, total, voice, round, resetCounter } = active
  const voiceMode = voice && request.source === 'acp-tool'
  const update = request.source === 'update'

  return (
    <EuCard className="eu-confirm">
      <EuHeader
        mark={update
          ? <Download size={16} strokeWidth={1.5} style={{ color: 'var(--color-fg)' }} />
          : <ShieldAlert size={16} strokeWidth={1.5} style={{ color: 'var(--color-orange)' }} />}
        title={update ? 'Nueva versión' : 'Solicitud de permiso'}
        lights={false}
        subtitle={total > 1 ? `${index} de ${total}` : undefined}
      />
      <div className="eu-well eu-bare" style={{ flex: 1, minHeight: 0, justifyContent: 'flex-start', gap: 12, padding: '4px 8px 8px', overflowY: 'auto' }}>
        {request.question && request.question !== request.details?.title ? (
          <div style={{ fontSize: '13px', color: 'var(--color-fg)' }}>{request.question}</div>
        ) : null}

        {request.notes?.length ? (
          <ul style={{ margin: 0, paddingLeft: 16, listStyle: 'disc', display: 'flex', flexDirection: 'column', gap: 3, fontSize: '11px', color: 'var(--color-fg-2)', lineHeight: 1.45 }}>
            {request.notes.map((n) => <li key={n}>{n}</li>)}
          </ul>
        ) : null}

        {showDetails && request.details ? <DetailsBlock details={request.details} /> : null}

        {voiceMode ? (
          <VoiceCountdown
            // Remount on round / reset to restart the countdown timer cleanly.
            key={`voice:${request.id}:${round}:${resetCounter}`}
            timeoutMs={voice.timeoutMs}
            questionReady={voice.questionReady}
          />
        ) : null}

        {/* Buttons always rendered (voice mode keeps them as fallback). */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {request.options.map((opt) => (
            <button key={opt.id} className="eu-option" data-intent={opt.intent} onClick={() => onRespond(opt.id)}>
              {opt.label}
            </button>
          ))}
        </div>

        {update ? null : <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 4 }}>
          {request.details ? (
            <>
              <button className="eu-text-btn" onClick={() => setShowDetails((v) => !v)}>
                {showDetails ? 'Ocultar detalles' : 'Ver detalles'}
              </button>
              <span style={{ color: 'var(--color-fg-tertiary)', opacity: 0.5, fontSize: '11px' }}>·</span>
            </>
          ) : null}
          <button className="eu-text-btn" onClick={() => onRespond(null)}>Cancelar</button>
        </div>}
      </div>
    </EuCard>
  )
}

export default function ConfirmationWindow() {
  const { active, respond } = useConfirmationQueue()

  if (!active) {
    // Window remains alive but empty between queue items. Render nothing
    // (window is hidden by main when queue drains).
    return null
  }

  return <ConfirmationCard active={active} onRespond={respond} />
}
