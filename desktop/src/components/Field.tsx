import type React from 'react'

export default function Field({ label, error, children }: { label: string; error?: string; children: React.ReactNode }) {
  return (
    <label className="eu-field-label">
      {label}
      {children}
      {error && <span style={{ color: 'var(--color-danger)' }}>{error}</span>}
    </label>
  )
}
