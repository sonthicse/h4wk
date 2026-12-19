import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router'
import { ApiError, type Schemas } from '@/api/client'
import { getJob } from '@/api/jobs'
import { applyCatalogRun, compareCatalogRun, discardCatalogRun, getCatalogRun, getVideoCatalog, reanalyzeCapture, runImageUrl, runMediaUrl } from '@/api/videos'
import { formatTime } from '@/lib/findings'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

const limit = 50
export const historyOffset = (value: string | null) => {
  const n = Number(value)
  return Number.isSafeInteger(n) && n >= 0 ? n : 0
}

export function useVideoHistory(videoId: string, captureOffset: number, runOffset: number) {
  return useQuery({
    queryKey: ['video-catalog', videoId, captureOffset, runOffset],
    queryFn: () => getVideoCatalog(videoId, captureOffset, runOffset),
    placeholderData: (previous, query) => query?.queryKey[1] === videoId ? previous : undefined,
    refetchInterval: 5000,
  })
}

function RunComparison({ videoId, runId, currentId }: { videoId: string; runId: string; currentId: string | null }) {
  const [open, setOpen] = useState(false)
  const query = useQuery({
    queryKey: ['run-comparison', videoId, runId, currentId],
    queryFn: ({ signal }) => compareCatalogRun(videoId, runId, signal),
    enabled: open,
    retry: false,
  })
  const summary = (label: string, side: Schemas['RunComparisonSide'] | null) => <div className="min-w-0 space-y-1 rounded-md border p-3">
    <p className="font-semibold">{label}</p>
    {side ? <>
      <p className="break-all">{side.run.id} · {side.run.capture}</p>
      <p className="break-words">Model: {side.models.join(', ') || side.run.model}</p>
      <p>Result saved: {side.finished_at ?? 'Unavailable'}</p>
      <p>Reported tokens: {side.input_tokens ?? '—'} in / {side.output_tokens ?? '—'} out</p>
      <p>Findings: {side.finding_count}</p>
    </> : <p>No current run.</p>}
  </div>
  const finding = (item: Schemas['AnalysisFinding'] | null, id?: string) => item && <div className="min-w-0 space-y-1">
    <p className="font-medium">{item.input.severity} · {item.input.category}</p>
    <ul>{item.evidence.map((ref) => <li key={ref.id} className="break-words">
      {ref.kind}{ref.start != null && ` · ${formatTime(ref.start)}`}: {ref.quote || ref.frame || ref.id}
      {id && ref.frame && <> · <a className="underline" href={runImageUrl(videoId, id, ref.id)} target="_blank" rel="noopener noreferrer" aria-label={`Open image for ${ref.id} (new tab)`}>Open image</a></>}
    </li>)}</ul>
  </div>
  return <details className="space-y-2 rounded-md border p-3" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold">Compare with current run</summary>
    {open && query.isPending && <p role="status">Loading comparison…</p>}
    {open && query.isError && <div className="space-y-1">
      <p role="alert" className="text-destructive">Could not compare these runs.</p>
      <Button type="button" size="sm" variant="outline" onClick={() => void query.refetch()}>Retry comparison</Button>
    </div>}
    {open && query.data && <>
      <div className="grid gap-2 sm:grid-cols-2">{summary('Current', query.data.current)}{summary('Draft', query.data.draft)}</div>
      {query.data.draft.run.incomplete && <p>Applying this partial draft keeps existing alert findings not covered by it.</p>}
      {query.data.changes.length === 0 && <p>No finding changes.</p>}
      <p>Unchanged findings: {query.data.unchanged}</p>
      <ul className="space-y-2">{query.data.changes.map(({ before, after }) => <li key={JSON.stringify((after ?? before)?.input)} className="space-y-1 rounded-md border p-3">
        <p className="font-semibold">{!before ? 'Added in draft' : !after ? 'Removed in draft' : before.input.severity !== after.input.severity ? `Severity: ${before.input.severity} → ${after.input.severity}` : 'Evidence changed'}</p>
        <div className="grid gap-2 sm:grid-cols-2">
          {before && <div className="min-w-0"><p className="text-muted-foreground">Current</p>{finding(before, query.data.current?.run.id)}</div>}
          {after && <div className="min-w-0"><p className="text-muted-foreground">Draft</p>{finding(after, runId)}</div>}
        </div>
      </li>)}</ul>
    </>}
  </details>
}

function RunDetail({ videoId, runId, currentId }: { videoId: string; runId: string; currentId: string | null }) {
  const player = useRef<HTMLVideoElement>(null)
  const [videoFailed, setVideoFailed] = useState(false)
  const client = useQueryClient()
  const runKey = ['video-catalog-run', videoId, runId] as const
  const refreshRun = () => Promise.all([
    client.invalidateQueries({ queryKey: runKey }),
    client.invalidateQueries({ queryKey: ['run-comparison', videoId] }),
    client.invalidateQueries({ queryKey: ['video-catalog', videoId] }),
  ])
  const decision = useMutation({
    mutationFn: ({ action, version }: { action: 'apply' | 'discard'; version: number }) =>
      action === 'apply' ? applyCatalogRun(videoId, runId, version) : discardCatalogRun(videoId, runId),
    onSuccess: async (_, { action }) => {
      await refreshRun()
      if (action === 'apply') await Promise.all([
        client.invalidateQueries({ queryKey: ['alerts'] }),
        client.invalidateQueries({ queryKey: ['alert', videoId] }),
        client.invalidateQueries({ queryKey: ['video-alert', videoId] }),
        client.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.status === 409) await refreshRun()
    },
  })
  const query = useQuery({
    queryKey: runKey,
    queryFn: ({ signal }) => getCatalogRun(videoId, runId, signal),
    retry: false,
  })
  if (query.isPending) return <p role="status">Loading run evidence…</p>
  if (query.isError) return <div className="space-y-2">
    <p role="alert" className="text-destructive">Could not load evidence for this run.</p>
    <Button type="button" size="sm" variant="outline" onClick={() => void query.refetch()}>Retry</Button>
  </div>
  const { run, evidence, analysis, comments, has_video: hasVideo } = query.data
  const images = new Set(evidence.items.flatMap((item) => 'frame' in item ? [item.id] : []))
  const controls = (item: { id: string; start?: number | null }) => <>
    {images.has(item.id) && <> · <a className="underline" href={runImageUrl(videoId, runId, item.id)} target="_blank" rel="noopener noreferrer" aria-label={`Open image for ${item.id} (new tab)`}>Open image</a></>}
    {hasVideo && !videoFailed && item.start != null && <> · <button type="button" className="underline" onClick={() => {
      if (!player.current || item.start == null) return
      player.current.currentTime = item.start
      player.current.focus()
      void player.current.play().catch(() => {})
    }}>Play at {formatTime(item.start)}</button></>}
  </>
  return <div className="space-y-3 text-sm">
    <p className="break-all">{run.id} · {run.status} · Capture: {run.capture}</p>
    {['draft', 'partial'].includes(run.status) && <RunComparison videoId={videoId} runId={runId} currentId={currentId} />}
    {['draft', 'partial'].includes(run.status) && <div className="flex flex-wrap gap-2">
      <Button type="button" size="sm" disabled={decision.isPending} onClick={() => {
        if (window.confirm(run.incomplete ? 'Apply this incomplete analysis? Existing findings not covered by it will be kept.' : 'Apply this draft as the current analysis and update the alert?')) {
          decision.mutate({ action: 'apply', version: run.base_version })
        }
      }}>Apply</Button>
      <Button type="button" size="sm" variant="outline" disabled={decision.isPending} onClick={() => {
        if (window.confirm('Discard this draft? The current analysis will not change.')) {
          decision.mutate({ action: 'discard', version: run.base_version })
        }
      }}>Discard</Button>
    </div>}
    {decision.isPending && <p role="status">Saving run decision…</p>}
    {decision.isError && <p role="alert" className="text-destructive">{decision.error.message}</p>}
    {decision.isSuccess && <p role="status">{decision.variables.action === 'apply' ? 'Draft applied.' : 'Draft discarded.'}</p>}
    {hasVideo ? <>
      {/* eslint-disable-next-line jsx-a11y/media-has-caption -- lời nói có mốc thời gian trong Media evidence */}
      <video ref={player} tabIndex={0} className="aspect-video w-full rounded-md bg-black" controls playsInline preload="none" aria-label="Video for this run" src={runMediaUrl(videoId, runId)} onError={() => setVideoFailed(true)} />
      {videoFailed && <p role="alert" className="text-destructive">Could not play the saved video for this run.</p>}
    </> : <p>No saved video for this run.</p>}
    <h4 className="font-semibold">Findings ({analysis.findings.length})</h4>
    {!analysis.findings.length && <p>No findings in this run.</p>}
    <ul className="space-y-3">{analysis.findings.map((finding) => <li key={JSON.stringify(finding.input)} className="space-y-1 rounded-md border p-3">
      <p className="font-medium">{finding.input.severity} · {finding.input.category}</p>
      <ul>{finding.evidence.map((item) => <li key={item.id} className="break-words">
        {item.kind}{item.start != null && ` · ${formatTime(item.start)}`}: {item.quote || item.frame || item.id}{controls(item)}
      </li>)}</ul>
    </li>)}</ul>
    <details>
      <summary>Media evidence ({evidence.items.length})</summary>
      <ul className="space-y-1">{evidence.items.map((item) => <li key={item.id} className="break-words">
        {item.kind}{item.start != null && ` · ${formatTime(item.start)}`}: {'text' in item ? item.text : item.frame}{controls(item)}
      </li>)}</ul>
    </details>
    <details>
      <summary>Comment snapshot ({comments.length})</summary>
      <ul className="space-y-1">{comments.map((comment) => <li key={comment.id} className="break-words">{comment.text}</li>)}</ul>
    </details>
  </div>
}

export function CaptureReanalyze({ videoId, capture, disabled }: { videoId: string; capture: string; disabled: boolean }) {
  const client = useQueryClient()
  const request = useMutation({
    mutationFn: () => reanalyzeCapture(videoId, capture),
    onSuccess: () => client.invalidateQueries({ queryKey: ['jobs-page'] }),
  })
  const jobId = request.data?.id
  const job = useQuery({
    queryKey: ['job', jobId],
    enabled: !!jobId,
    queryFn: async () => {
      const value = await getJob(jobId!)
      if (value.status === 'done') void client.invalidateQueries({ queryKey: ['video-catalog', videoId] })
      return value
    },
    refetchInterval: ({ state }) => state.data?.status === 'done' || state.data?.status === 'failed' ? false : 3000,
  })
  const state = job.data?.status
  return <div className="space-y-1">
    <Button type="button" size="sm" disabled={disabled || request.isPending || (!!jobId && !job.isError && state !== 'done' && state !== 'failed')} onClick={() => request.mutate()}>Reanalyze</Button>
    {request.isPending && <p role="status">Submitting reanalysis…</p>}
    {request.isError && <p role="alert" className="text-destructive">{request.error.message}</p>}
    {request.isSuccess && <p className="text-sm">
      <Link className="underline" to={`/jobs?${new URLSearchParams({ scope: 'all', selected: request.data.id })}`}>View reanalysis job</Link>
      {state && ` · ${state}`}
    </p>}
    {job.isError && <p role="alert" className="text-destructive">Could not refresh the job. Check Jobs for its status.</p>}
    {state === 'failed' && <p role="alert" className="text-destructive">{job.data?.error || 'Reanalysis failed.'}</p>}
    {state === 'done' && <p role="status">Reanalysis complete. Open the new draft under Runs.</p>}
  </div>
}

export default function VideoHistory({ catalog }: { catalog: ReturnType<typeof useVideoHistory> }) {
  const [params, setParams] = useSearchParams()
  const captureOffset = historyOffset(params.get('capture_offset'))
  const runOffset = historyOffset(params.get('run_offset'))
  const selectedRun = params.get('run')
  const selected = useRef<HTMLElement>(null)
  const loaded = !!catalog.data
  useEffect(() => {
    if (loaded && selectedRun && window.location.hash === '#run-evidence') {
      selected.current?.focus({ preventScroll: true })
      selected.current?.scrollIntoView({ block: 'start' })
    }
  }, [loaded, selectedRun])
  const runLink = (id?: string) => {
    const next = new URLSearchParams(params)
    if (id) next.set('run', id); else next.delete('run')
    return { search: next.toString() }
  }
  const page = (key: string, value: number) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, String(value)); else next.delete(key)
    setParams(next)
  }
  if (catalog.isPending) return <p>Loading history…</p>
  if (!catalog.data && !catalog.isError) return null
  return <Card>
    <CardHeader><CardTitle>Capture and run history</CardTitle><CardDescription>Open a published run to review its saved evidence.</CardDescription></CardHeader>
    <CardContent className="space-y-4">
      {catalog.isError && <p role="alert" className="text-sm text-destructive">Could not load video history.{catalog.data ? ' Showing the last available data.' : ''}</p>}
      {catalog.data && <>
        {catalog.isFetching && <p className="text-sm text-muted-foreground">Refreshing history…</p>}
        <section className="space-y-2"><h3 className="font-semibold">Captures</h3>
          {catalog.data.captures.length === 0 && <p className="text-sm">No captures on this page.</p>}
          <ul className="space-y-2">{catalog.data.captures.map(({ capture }) => <li key={capture} className="flex flex-wrap items-start justify-between gap-2 text-sm">
            <span className="break-all">{capture}</span>
            <CaptureReanalyze key={`${catalog.data!.video.id}:${capture}`} videoId={catalog.data!.video.id} capture={capture} disabled={catalog.isPlaceholderData} />
          </li>)}</ul>
          <div className="flex gap-2"><Button size="sm" variant="outline" disabled={!captureOffset || catalog.isPlaceholderData} onClick={() => page('capture_offset', Math.max(0, captureOffset - limit))}>Previous captures</Button><Button size="sm" variant="outline" disabled={catalog.data.captures.length < limit || catalog.isPlaceholderData} onClick={() => page('capture_offset', captureOffset + limit)}>Next captures</Button></div>
        </section>
        <section className="space-y-2"><h3 className="font-semibold">Runs</h3>
          {catalog.data.runs.length === 0 && <p className="text-sm">No runs on this page.</p>}
          <ul className="space-y-2">{catalog.data.runs.map((run) => <li key={run.id} className="break-words rounded-md border p-3 text-sm"><p className="break-all font-medium">{run.id}{run.id === catalog.data?.video.current_run_id && ' · Current'}</p><p>Status: {run.status} · Capture: {run.capture}</p><p>Model: {run.model} · Question: {run.question}</p>
            {['draft', 'applied', 'partial', 'discarded'].includes(run.status) && (
              <Link className="inline-block underline" to={runLink(run.id)} aria-current={selectedRun === run.id ? 'true' : undefined} preventScrollReset>Open run evidence<span className="sr-only"> for {run.id}</span></Link>
            )}
          </li>)}</ul>
          <div className="flex gap-2"><Button size="sm" variant="outline" disabled={!runOffset || catalog.isPlaceholderData} onClick={() => page('run_offset', Math.max(0, runOffset - limit))}>Previous runs</Button><Button size="sm" variant="outline" disabled={catalog.data.runs.length < limit || catalog.isPlaceholderData} onClick={() => page('run_offset', runOffset + limit)}>Next runs</Button></div>
        </section>
        {selectedRun && <section ref={selected} id="run-evidence" tabIndex={-1} className="space-y-2" aria-label="Selected run evidence">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-semibold">Run evidence</h3>
            <Link className="text-sm underline" to={runLink()} preventScrollReset>Close run</Link>
          </div>
          <RunDetail key={`${catalog.data.video.id}:${selectedRun}`} videoId={catalog.data.video.id} runId={selectedRun} currentId={catalog.data.video.current_run_id} />
        </section>}
      </>}
    </CardContent>
  </Card>
}
