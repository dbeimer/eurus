import DiffView from '../DiffView'

interface DiffContentProps {
  oldText: string
  newText: string
  path: string
}

export default function DiffContent({ oldText, newText, path }: DiffContentProps) {
  return (
    <div style={{ padding: '8px 12px' }}>
      <DiffView path={path} oldText={oldText} newText={newText} initialExpanded maxHeight="none" />
    </div>
  )
}
