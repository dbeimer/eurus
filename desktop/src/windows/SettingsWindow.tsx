import React from 'react'
import { EuCard } from '../components/EuWindow'
import SettingsDialog from '../components/SettingsDialog'

const SettingsWindow: React.FC = () => {
  const close = () => window.eurus?.windowClose()
  return (
    <EuCard>
      {/* Sidebar and title row come from the dialog's inline layout (EuSplit). */}
      <SettingsDialog inline onClose={close} onSaved={() => {}} />
    </EuCard>
  )
}

export default SettingsWindow
