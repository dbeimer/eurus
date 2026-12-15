import { connectIpc } from './api'
import React, { Suspense, lazy, useEffect } from 'react'
import ReactDOM from 'react-dom/client'
import { bootstrapAppearance } from './utils/applyAppearance'
import './index.css'

// Apply user appearance (background overlay intensity) to every window's
// document root, and follow live changes from SettingsDialog.
bootstrapAppearance()

// WKWebView ignores target="_blank": web links anywhere open in the default browser instead.
document.addEventListener('click', (e) => {
  const a = (e.target as Element | null)?.closest?.('a[href]') as HTMLAnchorElement | null
  if (!a || !/^(https?|mailto):/i.test(a.href)) return
  e.preventDefault()
  window.eurus?.openExternal(a.href)
})

const params = new URLSearchParams(window.location.search)
const windowType = params.get('window') || 'input'

// Each window loads only its own code: the orb doesn't pay for Monaco, pdf.js or the graph.
const InputWindow = lazy(() => import('./windows/InputWindow'))
const PanelWindow = lazy(() => import('./windows/PanelWindow'))
const ContentWindow = lazy(() => import('./windows/ContentWindow'))
const SettingsWindow = lazy(() => import('./windows/SettingsWindow'))
const ConfirmationWindow = lazy(() => import('./windows/ConfirmationWindow'))
const ConfigGraphWindow = lazy(() => import('./windows/ConfigGraphWindow'))
const SpecsWindow = lazy(() => import('./windows/SpecsWindow'))
const FlowsWindow = lazy(() => import('./windows/FlowsWindow'))
const ContextWindow = lazy(() => import('./windows/ContextWindow'))
const ConversationsWindow = lazy(() => import('./windows/ConversationsWindow'))
const AgentsWindow = lazy(() => import('./windows/AgentsWindow'))
const TerminalWindow = lazy(() => import('./windows/TerminalWindow'))
const HaloWindow = lazy(() => import('./windows/HaloWindow'))

function Root() {
  switch (windowType) {
    case 'input':
      return <InputWindow />
    case 'panel':
      return <PanelWindow panelId={params.get('id') || ''} />
    case 'content':
      return <ContentWindow contentId={params.get('id') || ''} />
    case 'settings':
      return <SettingsWindow />
    case 'confirmation':
      return <ConfirmationWindow />
    case 'config-graph':
      return <ConfigGraphWindow />
    case 'specs':
      return <SpecsWindow initialRoot={params.get('root')} />
    case 'flows':
      return <FlowsWindow initialFlow={params.get('flow')} initialRun={params.get('run')} />
    case 'context':
      return <ContextWindow />
    case 'conversations':
      return <ConversationsWindow />
    case 'agents':
      return <AgentsWindow />
    case 'terminal':
      return <TerminalWindow id={params.get('id') || 'eurus'} />
    case 'halo':
      return <HaloWindow />
    default:
      return <InputWindow />
  }
}

// Child effects run first, so the window's IPC listeners exist before the backend sees
// the window as loaded and starts sending to it.
function ConnectWhenMounted({ children }: { children: React.ReactNode }) {
  useEffect(() => { connectIpc() }, [])
  return children
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <Suspense fallback={null}>
      <ConnectWhenMounted>
        <Root />
      </ConnectWhenMounted>
    </Suspense>
  </React.StrictMode>
)
