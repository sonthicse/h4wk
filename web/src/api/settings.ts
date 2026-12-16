import { api, type Schemas } from '@/api/client'

export type SourcesSettings = Schemas['SourcesSettings']
export type SourceInfo = Schemas['SourceInfo']
export type SourceName = SourceInfo['name']
export type Cap = Schemas['Cap']
export type TestResult = Schemas['TestResult']
export type KeyInfo = Schemas['KeyInfo']

export const caps: Cap[] = [
  'video.metadata',
  'channel.metadata',
  'channel.videos',
  'playlist.videos',
  'video.transcripts',
  'video.comments',
  'video.thumbnails',
  'video.media',
]

export const sourceLabel: Record<SourceName, string> = {
  ytdlp: 'yt-dlp',
  youtube_api: 'YouTube Data API',
  supadata: 'Supadata',
  apify: 'Apify',
  transcriptapi: 'TranscriptAPI',
}

const source = (name: SourceName) => `/api/settings/sources/${encodeURIComponent(name)}`

export function getSourcesSettings(): Promise<SourcesSettings> {
  return api('/api/settings/sources')
}

export function putSourcesSettings(body: Schemas['SourcesUpdate']): Promise<SourcesSettings> {
  return api('/api/settings/sources', { method: 'PUT', body })
}

export function setSourceKey(name: SourceName, value: string): Promise<KeyInfo> {
  return api(`${source(name)}/key`, { method: 'PUT', body: { value } })
}

export function testSource(name: SourceName): Promise<TestResult> {
  return api(`${source(name)}/test`, { method: 'POST' })
}

export function resumeSource(name: SourceName): Promise<SourceInfo> {
  return api(`${source(name)}/resume`, { method: 'POST' })
}

export type AISettings = Schemas['AISettings']
export type AIProvider = Schemas['ProviderSettings']
export type AITestResult = Schemas['AITestResult']

export function getAISettings(): Promise<AISettings> {
  return api('/api/settings/ai')
}

export function putAISettings(body: AISettings): Promise<AISettings> {
  return api('/api/settings/ai', { method: 'PUT', body })
}

export function testAI(provider: AIProvider['provider']): Promise<AITestResult> {
  return api(`/api/settings/ai/${encodeURIComponent(provider)}/test`, { method: 'POST' })
}

export type JevUsage = Schemas['JevUsage']
export type JevUsagePeriod = JevUsage['period']
export type JevTestResult = Schemas['JevTestResult']

export function getJevSettings(): Promise<Schemas['JevSettingsView']> {
  return api('/api/settings/jev')
}

export function setJevKey(value: string): Promise<KeyInfo> {
  return api('/api/settings/jev/key', { method: 'PUT', body: { value } })
}

export function deleteJevKey(): Promise<KeyInfo> {
  return api('/api/settings/jev/key', { method: 'DELETE' })
}

export function getJevUsage(period: JevUsagePeriod): Promise<JevUsage> {
  return api(`/api/settings/jev/usage?period=${period}`)
}

export function testJev(): Promise<JevTestResult> {
  return api('/api/settings/jev/test', { method: 'POST' })
}

export type WatchlistSettings = Schemas['WatchlistSettingsView']

export function getWatchlistSettings(): Promise<WatchlistSettings> {
  return api('/api/settings/watchlist')
}

export function putWatchlistSettings(body: Schemas['WatchlistSettingsUpdate']): Promise<WatchlistSettings> {
  return api('/api/settings/watchlist', { method: 'PUT', body })
}
