import React from 'react'
import { Network } from 'lucide-react'
import { EuCard, EuHeader } from '../components/EuWindow'
import ConfigGraph from '../components/configGraph/ConfigGraph'

const ConfigGraphWindow: React.FC = () => (
  <EuCard>
    <EuHeader mark={<Network size={16} strokeWidth={1.5} />} title="Mapa de configuración" />
    <div className="eu-well eu-fill">
      <ConfigGraph />
    </div>
  </EuCard>
)

export default ConfigGraphWindow
