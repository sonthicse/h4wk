import { api, type Schemas } from '@/api/client'

export type Alert = Schemas['Alert']
export type AlertStatus = Alert['status']
export type Severity = NonNullable<Alert['severity']>
export type AlertFilters = { q: string; status: AlertStatus | ''; severity: Severity | ''; offset: number }

export function listAlerts(filters: AlertFilters): Promise<Schemas['AlertPage']> {
  const params = new URLSearchParams({ offset: String(filters.offset), limit: '20' })
  if (filters.q) params.set('q', filters.q)
  if (filters.status) params.set('status', filters.status)
  if (filters.severity) params.set('severity', filters.severity)
  return api(`/api/alerts?${params}`)
}

export function getAlert(videoId: string): Promise<Alert> {
  return api(`/api/alerts/${encodeURIComponent(videoId)}`)
}

export function decideAlert(videoId: string, body: Schemas['h4wk__api__alerts__DecisionBody']): Promise<Alert> {
  return api(`/api/alerts/${encodeURIComponent(videoId)}/decisions`, { method: 'POST', body })
}

export function markFinding(videoId: string, key: string, body: Schemas['FindingBody']): Promise<Alert> {
  return api(`/api/alerts/${encodeURIComponent(videoId)}/findings/${encodeURIComponent(key)}`, { method: 'PUT', body })
}
