import { api, type Schemas } from '@/api/client'

export type MonitorScope = 'monitored' | 'archived'
export type MonitorChannel = Schemas['MonitorChannel']
export type MonitorChannelDetail = Schemas['MonitorChannelDetail']
export type MonitorChannelPage = Schemas['MonitorChannelPage']
export type MonitorSchedule = Schemas['MonitorSchedule']
export type MonitorVideo = Schemas['MonitorVideo']

export const channelQueryKey = (scope: MonitorScope, offset: number, q = '') => ['monitor-channels', scope, offset, q] as const
export const channelDetailQueryKey = (id: string) => ['monitor-channel', id] as const
export const catalogQueryKey = (channelId: string | null, offset: number, q = '') => ['monitor-videos', channelId, offset, q] as const

export function getMonitorCommentQueue(): Promise<Schemas['MonitorCommentQueue']> {
  return api('/api/monitor/comment-queue')
}

export function listMonitorChannels(scope: MonitorScope, offset: number, q = ''): Promise<MonitorChannelPage> {
  return api(`/api/monitor/channels?${new URLSearchParams({ scope, q, offset: String(offset), limit: '50' })}`)
}

export function addMonitorChannel(body: Schemas['AddMonitorChannelBody']): Promise<MonitorChannel> {
  return api('/api/monitor/channels', { method: 'POST', body })
}

export function getMonitorChannel(id: string): Promise<MonitorChannelDetail> {
  return api(`/api/monitor/channels/${encodeURIComponent(id)}`)
}

export function changeMonitorChannel(id: string, action: 'archive' | 'restore'): Promise<void> {
  return api(`/api/monitor/channels/${encodeURIComponent(id)}/${action}`, { method: 'POST' })
}

export function changeMonitorInterval(id: string, kind: MonitorSchedule['kind'], seconds: number): Promise<void> {
  const body: Schemas['MonitorIntervalBody'] = { interval_seconds: seconds }
  return api(`/api/monitor/channels/${encodeURIComponent(id)}/schedules/${encodeURIComponent(kind)}`, { method: 'PATCH', body })
}

export function listMonitorVideos(channelId: string | null, offset: number, q = ''): Promise<Schemas['MonitorVideoPage']> {
  const params = new URLSearchParams({ q, offset: String(offset), limit: '50' })
  if (channelId) params.set('channel_id', channelId)
  return api(`/api/monitor/videos?${params}`)
}
