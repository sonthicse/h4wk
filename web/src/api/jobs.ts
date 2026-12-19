import { api, type Schemas } from '@/api/client'

export type Job = Schemas['Job']
export type JobScope = 'active' | 'history' | 'all'

export function collect(url: string, force = false): Promise<Job[]> {
  return api('/api/collect', { method: 'POST', body: { url, force } })
}

export function listJobsPage(scope: JobScope, offset: number) {
  return api<Schemas['JobPage']>(`/api/jobs/page?${new URLSearchParams({ scope, offset: String(offset), limit: '50' })}`)
}

export type JobEventView = 'tasks' | 'logs' | 'errors'

export function getJobEvents(id: string, view: JobEventView, before?: number, signal?: AbortSignal) {
  const params = new URLSearchParams({ view })
  if (before !== undefined) params.set('before_id', String(before))
  return api<Schemas['JobEventPage']>(`/api/jobs/${encodeURIComponent(id)}/events?${params}`, { signal })
}

export function getJob(id: string) {
  return api<Job>(`/api/jobs/${encodeURIComponent(id)}`)
}
