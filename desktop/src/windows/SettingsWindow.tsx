import React from 'react'
import { Settings } from 'lucide-react'
import { EuCard, EuHeader } from '../components/EuWindow'
import SettingsDialog from '../components/SettingsDialog'

const SettingsWindow: React.FC = () => {
  const close = () => window.eurus?.windowClose()
  return (
    <EuCard>
      <EuHeader mark={<Settings size={16} strokeWidth={1.5} />} title="Ajustes" />
      {/* No well: the tabs and the form sit straight on the card, under the header. */}
      <div className="eu-fill" style={{ display: 'flex', flexDirection: 'column', borderTop: '0.5px solid rgba(255,255,255,0.1)' }}>
        <SettingsDialog inline onClose={close} onSaved={() => {}} />
      </div>
    </EuCard>
  )
}

export default SettingsWindow
