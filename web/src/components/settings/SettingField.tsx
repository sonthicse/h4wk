import { useId, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

export default function SettingField({ label, display, value, onChange, secret = false, disabled }: {
  label: string; display: string; value: string; onChange: (value: string) => void; secret?: boolean; disabled?: boolean
}) {
  const id = useId()
  const [editing, setEditing] = useState(false)
  return <div className="flex items-center gap-2 text-sm">
    {editing ? <label htmlFor={id} className="shrink-0 font-semibold">{label}</label> : <span className="shrink-0 font-semibold">{label}</span>}
    {editing ? <Input id={id} className="min-w-0 flex-1" type={secret ? 'password' : 'url'} autoComplete="off" autoFocus value={value} disabled={disabled} onChange={event => onChange(event.target.value)} /> : <code id={id} className="min-w-0 flex-1 break-all rounded-md border bg-muted px-3 py-1.5" aria-label={label}>{display || 'Not set'}</code>}
    <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => setEditing(open => !open)}>{editing ? 'Done' : secret ? 'Change key' : 'Change endpoint'}</Button>
  </div>
}
