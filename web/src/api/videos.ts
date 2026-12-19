import { api, ApiError, type Schemas } from '@/api/client'

export type VideoDetail = Schemas['VideoDetail']
export type CaptureSummary = Schemas['CaptureSummary']
export type VideoComment = Schemas['Comment']
export type CaptureDetail = Schemas['CaptureDetail']
export type Manifest = Schemas['Manifest']
export type SourceCall = Schemas['SourceCall']
export type SourceStatus = SourceCall['status']
export type VerifyResult = Schemas['VerifyResult']
export type VerifyFile = Schemas['FileResult']
export type VerifyStatus = Schemas['FileStatus']

const vid = (id: string) => `/api/videos/${encodeURIComponent(id)}`
const cap = (capture?: string) => (capture ? `?capture=${encodeURIComponent(capture)}` : '')

async function orNull<T>(p: Promise<T>): Promise<T | null> {
  try {
    return await p
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null
    throw e
  }
}

export function getVideoCatalog(id: string, captureOffset: number, runOffset: number): Promise<Schemas['CatalogDetail'] | null> {
  const params = new URLSearchParams({ capture_offset: String(captureOffset), run_offset: String(runOffset), limit: '50' })
  return orNull(api(`/api/video-catalog/${encodeURIComponent(id)}?${params}`))
}

export function reanalyzeCapture(videoId: string, capture: string): Promise<Schemas['Job']> {
  return api(`/api/video-catalog/${encodeURIComponent(videoId)}/captures/${encodeURIComponent(capture)}/reanalyze`, { method: 'POST' })
}

const catalogRunUrl = (videoId: string, runId: string) =>
  `/api/video-catalog/${encodeURIComponent(videoId)}/runs/${encodeURIComponent(runId)}`

export function getCatalogRun(videoId: string, runId: string, signal?: AbortSignal): Promise<Schemas['CatalogRunDetail']> {
  return api(catalogRunUrl(videoId, runId), { signal })
}

export function getSavedMedia(videoId: string, signal?: AbortSignal): Promise<Schemas['SavedMedia'] | null> {
  return api(`/api/video-catalog/${encodeURIComponent(videoId)}/media-evidence`, { signal })
}

export function compareCatalogRun(videoId: string, runId: string, signal?: AbortSignal): Promise<Schemas['RunComparison']> {
  return api(`${catalogRunUrl(videoId, runId)}/comparison`, { signal })
}

export function applyCatalogRun(videoId: string, runId: string, expectedVersion: number): Promise<void> {
  const body: Schemas['ApplyRunBody'] = { expected_version: expectedVersion }
  return api(`${catalogRunUrl(videoId, runId)}/apply`, { method: 'POST', body })
}

export function discardCatalogRun(videoId: string, runId: string): Promise<void> {
  return api(`${catalogRunUrl(videoId, runId)}/discard`, { method: 'POST' })
}

export const runMediaUrl = (videoId: string, runId: string) => `${catalogRunUrl(videoId, runId)}/media`

export const runImageUrl = (videoId: string, runId: string, evidenceId: string) =>
  `${catalogRunUrl(videoId, runId)}/image?${new URLSearchParams({ evidence_id: evidenceId })}`

export function getVideo(id: string): Promise<VideoDetail | null> {
  return orNull(api(vid(id)))
}

export function listTranscripts(id: string, capture?: string): Promise<Schemas['Transcript'][]> {
  return api(`${vid(id)}/transcripts${cap(capture)}`)
}

export function listComments(id: string, capture?: string): Promise<VideoComment[]> {
  return api(`${vid(id)}/comments${cap(capture)}`)
}

export function getCommentEvidence(id: string, params: URLSearchParams): Promise<Schemas['CommentEvidence']> {
  return api(`${vid(id)}/comment-evidence?${params}`)
}

export function getCapture(id: string, capture: string): Promise<CaptureDetail | null> {
  return orNull(api(`${vid(id)}/captures/${encodeURIComponent(capture)}`))
}

export function verifyCapture(id: string, capture: string): Promise<VerifyResult> {
  return api(`${vid(id)}/captures/${encodeURIComponent(capture)}/verify`, { method: 'POST' })
}

export const mediaUrl = (id: string, capture?: string) => `${vid(id)}/media${cap(capture)}`

export const captureFileUrl = (id: string, capture: string, path: string) =>
  `${vid(id)}/captures/${encodeURIComponent(capture)}/files/${path.split('/').map(encodeURIComponent).join('/')}`
