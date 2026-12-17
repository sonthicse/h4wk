import { api, type Schemas } from '@/api/client'

export type MonitorScope = 'monitored' | 'archived'
export type MonitorChannel = Schemas['MonitorChannel']
export type MonitorChannelDetail = Schemas['MonitorChannelDetail']
export type MonitorChannelPage = Schemas['MonitorChannelPage']
export type MonitorSchedule = Schemas['MonitorSchedule']
export type CatalogVideo = Schemas['CatalogVideo']
export type CatalogPage = Schemas['CatalogPage']

export const channelQueryKey = (scope: MonitorScope, offset: number) => ['monitor-channels', scope, offset] as const
export const channelDetailQueryKey = (id: string) => ['monitor-channel', id] as const
export const catalogQueryKey = (channelId: string | null, offset: number) => ['monitor-videos', channelId, offset] as const

export function listMonitorChannels(scope: MonitorScope, offset: number): Promise<MonitorChannelPage> {
  return api(`/api/monitor/channels?${new URLSearchParams({ scope, offset: String(offset), limit: '50' })}`)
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

export function listCatalogVideos(channelId: string | null, offset: number): Promise<CatalogPage> {
  const params = new URLSearchParams({ offset: String(offset), limit: '50' })
  if (channelId) params.set('channel_id', channelId)
  return api(`/api/video-catalog?${params}`)
}
