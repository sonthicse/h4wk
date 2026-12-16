import { api, type Schemas } from '@/api/client'

export type Job = Schemas['Job']
export type CollectLevel = Schemas['CollectLevel']
export type JobScope = 'active' | 'history' | 'all'

export function collect(url: string, level: CollectLevel, force = false): Promise<Job[]> {
  return api('/api/collect', { method: 'POST', body: { url, level, force } })
}

export function listJobs(): Promise<Job[]> {
  return api('/api/jobs')
}

export function reanalyze(videoIds?: string[]): Promise<Job[]> {
  return api('/api/reanalyze', { method: 'POST', body: { video_ids: videoIds ?? null } })
}

export function listJobsPage(scope: JobScope, offset: number) {
  return api<Schemas['JobPage']>(`/api/jobs/page?${new URLSearchParams({ scope, offset: String(offset), limit: '50' })}`)
}

export function getJob(id: string) {
  return api<Job>(`/api/jobs/${encodeURIComponent(id)}`)
}
