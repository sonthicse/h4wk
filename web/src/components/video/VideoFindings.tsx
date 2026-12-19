import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { decideAlert, getAlert, getAlertPreview, markFinding, type AlertStatus } from '@/api/alerts'
import { ApiError, type Schemas } from '@/api/client'
import { captureFileUrl, getCatalogRun, getSavedMedia, listTranscripts, mediaUrl, runImageUrl, runMediaUrl } from '@/api/videos'
import { useVideoHistory } from '@/components/video/VideoHistory'
import { formatTime } from '@/lib/findings'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const tabs = { overview: 'Overview', transcript: 'Transcript', comments: 'Comments', keyframes: 'Keyframes', ocr: 'OCR', history: 'History' }
const sourceLabels: Record<string, string> = { speech: 'Transcript', transcript: 'Transcript', frame: 'Keyframe', thumbnail: 'Thumbnail', ocr: 'OCR', comment: 'Comment', title: 'Title', description: 'Description' }
const statusLabels: Record<AlertStatus, string> = { pending: 'Pending', confirmed: 'Confirmed', false_positive: 'False positive', needs_evidence: 'Needs evidence' }
const findingInfo = (row: Finding) => (row.alert?.finding ?? row.run?.input)!
type ReviewAction = { status: Exclude<AlertStatus, 'pending'> } | { key: string; falsePositive: boolean }


type Finding = {
  key: string
  alert?: Schemas['FindingView']
  run?: Schemas['AnalysisFinding']
  runId?: string
}

function commentHref(url: URLSearchParams, ref: Schemas['CommentRef']) {
  const params = new URLSearchParams(url)
  params.set('tab', 'comments')
  params.set('evidence_video_id', ref.video_id)
  params.set('comment_id', ref.comment_id)
  params.set('version', ref.version)
  params.set('kind', ref.kind)
  if (ref.parent_id) params.set('parent_id', ref.parent_id); else params.delete('parent_id')
  if (ref.parent_version != null) params.set('parent_version', String(ref.parent_version)); else params.delete('parent_version')
  return `?${params}`
}

function analysisStatus(latest: Schemas['CatalogRun'] | null | undefined, run: Schemas['CatalogRunDetail'] | undefined) {
  if (latest?.status === 'running') return 'Analysis in progress.'
  if (latest?.status === 'failed') return 'Latest analysis failed.'
  if (latest?.incomplete && latest.status !== 'discarded') return 'Analysis incomplete: some data was unavailable.'
  if (latest?.status === 'draft') return 'Analysis complete. Draft awaiting Apply.'
  if (run?.run.incomplete) return 'Current analysis incomplete: some data was unavailable.'
  if (run) return run.analysis.findings.length ? 'Current analysis complete.' : 'Current analysis complete with no findings.'
  return 'No applied video analysis.'
}

export default function VideoFindings({ videoId, catalog, savedMediaCapture, duration, metrics, tab, onTabChange, comments, history }: {
  videoId: string
  catalog: ReturnType<typeof useVideoHistory>
  savedMediaCapture?: string
  duration?: number | null
  metrics: ReactNode
  tab: string
  onTabChange: (tab: string) => void
  comments: ReactNode
  history: ReactNode
}) {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const client = useQueryClient()
  const [opened, setOpened] = useState<{ key: string; runId?: string }>()
  const [search, setSearch] = useState('')
  const [source, setSource] = useState('')
  const [mediaState, setMediaState] = useState<{ src?: string; duration?: number; failed?: boolean }>()
  const activeTab = Object.hasOwn(tabs, tab) ? tab : tab === 'captures' ? 'history' : 'overview'
  const [trackIndex, setTrackIndex] = useState(0)
  const [sentence, setSentence] = useState<{ source: string; id: string }>()
  const [image, setImage] = useState<{ runId: string; id: string }>()
  const [failedImageUrl, setFailedImageUrl] = useState<string>()
  const player = useRef<HTMLVideoElement>(null)
  const metadata = useRef<HTMLDivElement>(null)
  const visual = useRef<HTMLDivElement>(null)
  const speech = useRef<HTMLLIElement>(null)
  const commentPanel = useRef<HTMLDivElement>(null)
  const currentId = catalog.data?.video.current_run_id
  const alert = useQuery({
    queryKey: ['video-alert', videoId],
    queryFn: async () => {
      try { return await getAlert(videoId) }
      catch (error) { if (error instanceof ApiError && error.status === 404) return null; throw error }
    },
    refetchInterval: 5000,
  })
  const review = useMutation({
    mutationFn: (action: ReviewAction) => {
      const current = alert.data!
      return 'status' in action
        ? decideAlert(videoId, { expected_version: current.version, status: action.status, note: '' })
        : markFinding(videoId, action.key, { expected_version: current.version, false_positive: action.falsePositive })
    },
    onSuccess: updated => {
      client.setQueryData(['video-alert', videoId], updated)
      client.setQueryData(['alert', videoId], updated)
      void client.invalidateQueries({ queryKey: ['alerts'] })
      void client.invalidateQueries({ queryKey: ['dashboard', 'alerts'] })
      void client.invalidateQueries({ queryKey: ['monitor-videos'] })
    },
    onError: error => {
      if (error instanceof ApiError && error.status === 409) {
        void client.invalidateQueries({ queryKey: ['video-alert', videoId] })
      }
    },
  })
  const current = useQuery({
    queryKey: ['video-catalog-run', videoId, currentId],
    queryFn: ({ signal }) => getCatalogRun(videoId, currentId!, signal),
    enabled: !!currentId,
    retry: false,
  })
  const poster = useQuery({ queryKey: ['alert-preview', videoId], queryFn: () => getAlertPreview(videoId) }).data
  const posterUrl = poster?.thumbnail ? captureFileUrl(videoId, poster.capture, poster.thumbnail) : undefined
  const run = current.data
  const playerCapture = run?.has_video ? run.run.capture : savedMediaCapture
  const transcripts = useQuery({ queryKey: ['saved-transcripts', videoId, playerCapture], queryFn: () => listTranscripts(videoId, playerCapture), enabled: activeTab === 'transcript', refetchInterval: 5000 })
  const tracks = transcripts.data?.filter(track => track.segments.length > 0) ?? []
  const track = tracks[trackIndex] ?? tracks[0]
  const mediaTab = activeTab === 'transcript' || activeTab === 'keyframes' || activeTab === 'ocr'
  const savedMedia = useQuery({
    queryKey: ['saved-media', videoId, catalog.data?.latest_run?.id, catalog.data?.latest_run?.status],
    queryFn: ({ signal }) => getSavedMedia(videoId, signal),
    enabled: mediaTab && !catalog.isPending,
    refetchInterval: catalog.data?.latest_run?.status === 'running' ? 5000 : false,
  })
  const evidenceRunId = run?.run.id ?? savedMedia.data?.evidence.run_id
  const evidenceCapture = run?.run.capture ?? savedMedia.data?.evidence.capture
  const sttTrack = savedMedia.data?.speech_to_text
  const rows = new Map<string, Finding>()
  run?.analysis.findings.forEach((item, index) => {
    const key = run.analysis.finding_keys[index]
    rows.set(key, { key, run: item, runId: run.run.id })
  })
  for (const item of alert.data?.findings ?? []) {
    rows.set(item.key, { ...rows.get(item.key), key: item.key, alert: item })
  }
  const filtered = [...rows.values()].filter(row => {
    const info = findingInfo(row)
    return (!source || info.source_kind === source) &&
      [info.category, info.entity, info.quote, info.source_kind].some(value => value?.toLowerCase().includes(search.trim().toLowerCase()))
  })
  const visible = filtered.find(row => row.key === opened?.key && row.runId === opened?.runId) ?? filtered[0]
  const types = [...new Set([...rows.values()].map(row => findingInfo(row).source_kind))].sort()

  const items = run?.evidence.items ?? savedMedia.data?.evidence.items ?? []
  const byId = new Map(items.map(item => [item.id, item]))
  const speechId = sentence?.source === evidenceRunId ? sentence?.id : undefined
  const selectedImage = image && image.runId === evidenceRunId ? byId.get(image.id) : undefined
  const show = (element: HTMLElement | null) => {
    element?.focus({ preventScroll: true })
    element?.scrollIntoView({ block: 'nearest' })
  }
  const playerSrc = run?.has_video ? runMediaUrl(videoId, run.run.id) : savedMediaCapture ? mediaUrl(videoId, savedMediaCapture) : undefined
  const mediaFailed = mediaState?.src === playerSrc && mediaState?.failed
  const length = mediaState?.src === playerSrc ? mediaState?.duration ?? duration : duration
  const canSeek = (capture?: string) => !!playerSrc && !mediaFailed && capture === playerCapture
  function seek(start: number, capture?: string) {
    if (canSeek(capture) && player.current) player.current.currentTime = start
  }
  function selectSpeech(id: string, start: number) {
    if (!evidenceRunId) return
    onTabChange('transcript')
    setSentence({ source: evidenceRunId, id })
    seek(start, evidenceCapture)
    requestAnimationFrame(() => show(speech.current))
  }
  function transcriptRows(item: Schemas['Transcript'], source: string, capture?: string) {
    return item.segments.map((segment, index) => {
      const id = String(index)
      const selected = sentence?.source === source && sentence.id === id
      const label = `${formatTime(segment.start)} · ${segment.text}`
      return <li key={id} className="rounded-md p-2 text-sm whitespace-pre-wrap break-words aria-current:bg-accent" aria-current={selected ? 'true' : undefined}>
        {canSeek(capture) ? <button type="button" className="text-left" onClick={() => { setSentence({ source, id }); seek(segment.start, capture) }}>{label}</button> : label}
      </li>
    })
  }
  function selectImage(id: string) {
    if (!evidenceRunId) return
    const item = byId.get(id)
    if (!item || !('frame' in item)) return
    onTabChange(item.kind === 'ocr' ? 'ocr' : 'keyframes')
    setImage({ runId: evidenceRunId, id })
    if (item.start != null) seek(item.start, evidenceCapture)
    requestAnimationFrame(() => show(visual.current))
  }
  function openFinding(row: Finding, at?: number) {
    setOpened({ key: row.key, runId: row.runId })
    const ref = at == null ? row.alert?.finding.comment_ref : undefined
    if (ref) {
      navigate(commentHref(params, ref), { preventScrollReset: true })
      requestAnimationFrame(() => show(commentPanel.current))
      return
    }
    const item = row.run?.evidence.map(ref => byId.get(ref.id)).find(item => item && (at == null || item.start === at))
    if (item?.kind === 'speech') selectSpeech(item.id, item.start)
    else if (item && 'frame' in item) selectImage(item.id)
    else {
      const comment = row.run?.evidence.find(ref => ref.kind === 'comment')
      if (at == null && comment && row.runId) {
        navigate(commentHref(params, { video_id: videoId, comment_id: comment.id.replace(/^comment:/, ''), kind: 'run', version: row.runId }), { preventScrollReset: true })
        requestAnimationFrame(() => show(commentPanel.current))
      }
    }
  }
  const markers = new Map<number, Finding>()
  for (const row of filtered) for (const ref of row.run?.evidence ?? []) {
    const time = byId.get(ref.id)?.start
    if (time != null && !markers.has(time)) markers.set(time, row)
  }
  const reviewDisabled = review.isPending || alert.isError || alert.isFetching

  return <section className="space-y-3">
    <Card><CardContent className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2"><h2 className="font-semibold">Alert review</h2>
        {alert.data ? <><Badge variant="outline">{statusLabels[alert.data.status]}</Badge>{alert.data.severity && <Badge className="capitalize">{alert.data.severity}</Badge>}</> : <span className="text-sm text-muted-foreground">{alert.isPending ? 'Loading…' : alert.isError ? 'Could not load alert' : 'No alert'}</span>}
      </div>
      {alert.data && <div className="flex flex-wrap gap-2">{(['confirmed', 'false_positive', 'needs_evidence'] as const).map(status => <Button key={status} size="sm" variant={status === 'confirmed' ? 'default' : 'outline'} disabled={reviewDisabled} onClick={() => review.mutate({ status })}>{status === 'confirmed' ? 'Confirm' : statusLabels[status]}</Button>)}</div>}
      {review.isError && <p role="alert" className="w-full text-sm text-destructive">{review.error instanceof ApiError && review.error.status === 409 ? 'This alert changed. Review the latest version and try again.' : review.error.message}</p>}
    </CardContent></Card>
    <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Card><CardHeader><CardTitle>Video player</CardTitle><CardDescription>Saved local media</CardDescription></CardHeader><CardContent className="space-y-3">
        {playerSrc && !mediaFailed ? <video key={playerSrc} ref={player} className="aspect-video w-full rounded-md bg-black" controls playsInline preload="metadata" aria-label="Saved video" src={playerSrc} poster={posterUrl} onError={() => setMediaState({ src: playerSrc, failed: true })} onLoadedMetadata={event => {
          if (Number.isFinite(event.currentTarget.duration)) setMediaState({ src: playerSrc, duration: event.currentTarget.duration })
        }} /> : <div className="grid aspect-video place-items-center rounded-md bg-muted p-3 text-center text-sm text-muted-foreground">{mediaFailed ? 'Could not play the saved video.' : 'No saved video available.'}</div>}
        {canSeek(evidenceCapture) && length != null && length > 0 && markers.size > 0 && <div className="relative mx-3 h-6" role="group" aria-label="Finding markers">
          <div className="absolute top-1/2 w-full border-t" aria-hidden="true" />
          {[...markers].filter(([time]) => time <= length).sort(([a], [b]) => a - b).map(([time, row]) => <button key={time} type="button" title={formatTime(time)} aria-label={`Open ${findingInfo(row).category} at ${formatTime(time)}`} className="absolute top-0 grid size-6 -translate-x-1/2 place-items-center rounded-full focus-visible:ring-2" style={{ left: `${time / length * 100}%` }} onClick={() => openFinding(row, time)}><span className="size-2 rounded-full bg-primary" /></button>)}
        </div>}
        {metrics}
      </CardContent></Card>
      <Card><CardHeader><CardTitle>Findings <Badge variant="secondary">{rows.size}</Badge></CardTitle><CardDescription>Inspect evidence and review findings.</CardDescription></CardHeader><CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2"><Input className="min-w-32 flex-1" aria-label="Search findings" placeholder="Search findings…" value={search} onChange={event => setSearch(event.target.value)} /><select aria-label="Finding type" className="max-w-full rounded-md border bg-background px-2 text-sm" value={source} onChange={event => setSource(event.target.value)}><option value="">All types</option>{types.map(kind => <option key={kind} value={kind}>{sourceLabels[kind] ?? kind}</option>)}</select></div>
        {current.isError && <p role="alert" className="text-sm">Could not load current run findings.</p>}
        <ul aria-label="Finding list" className="max-h-80 space-y-2 overflow-y-auto p-0.5">{filtered.map(row => {
          const info = findingInfo(row)
          const time = row.run?.evidence.map(ref => byId.get(ref.id)?.start).find(value => value != null)
          return <li key={row.key}><button type="button" aria-pressed={visible?.key === row.key} className="w-full rounded-md border p-2 text-left text-sm aria-pressed:border-primary aria-pressed:bg-accent" onClick={() => openFinding(row)}>
            <span className="block break-words font-semibold">{info.category}{info.entity && ` · ${info.entity}`}</span>
            <span className="mt-1 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground"><span>{sourceLabels[info.source_kind] ?? info.source_kind} · {time == null ? 'No timestamp' : formatTime(time)}</span><Badge variant="outline">{row.alert?.false_positive ? 'False positive' : row.alert ? 'In alert' : info.severity}</Badge></span>
          </button></li>
        })}</ul>
        {!filtered.length && <p role="status" className="text-sm text-muted-foreground">{alert.isPending || (currentId && current.isPending) ? 'Loading findings…' : 'No matching findings.'}</p>}
      </CardContent></Card>
    </div>
    {visible && <section aria-label="Selected finding" className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1"><h3 className="break-words font-semibold">{findingInfo(visible).category}</h3>
          <div className="flex flex-wrap gap-2"><Badge className="capitalize">{findingInfo(visible).severity}</Badge>{visible.alert?.false_positive && <Badge variant="outline">False positive</Badge>}{visible.run && run && <span className="text-sm text-muted-foreground">{run.run.model}</span>}</div>
        </div>
        {visible.alert && <Button size="sm" variant="outline" disabled={reviewDisabled} onClick={() => review.mutate({ key: visible.key, falsePositive: !visible.alert!.false_positive })}>{visible.alert.false_positive ? 'Undo false positive' : 'Mark false positive'}</Button>}
      </div>
      {visible.run && <ul aria-label="Current run evidence" className="space-y-1">
        {visible.run.evidence.map(ref => {
          const item = byId.get(ref.id)
          const link = ref.kind === 'comment' && visible.runId ? commentHref(params, { video_id: videoId, comment_id: ref.id.replace(/^comment:/, ''), kind: 'run', version: visible.runId }) : null
          return <li key={ref.id} className="break-words">
            <span>{ref.kind}{item?.start != null && ` · ${formatTime(item.start)}`}: {ref.quote ?? ref.frame ?? ref.id}</span>{' '}
            {item?.kind === 'speech' && <button type="button" className="underline" onClick={() => selectSpeech(item.id, item.start)}>Open sentence</button>}
            {item && 'frame' in item && <button type="button" className="underline" onClick={() => selectImage(item.id)}>Open image evidence</button>}
            {(ref.kind === 'title' || ref.kind === 'description') && <button type="button" className="underline" onClick={() => { onTabChange('overview'); requestAnimationFrame(() => show(metadata.current?.querySelector<HTMLElement>(`[data-field="${ref.kind}"]`) ?? null)) }}>Open {ref.kind}</button>}
            {link && <Link className="underline" to={link}>Open comment</Link>}
          </li>
        })}
      </ul>}
      {visible.alert && (!visible.run || visible.alert.finding.comment_ref?.kind === 'monitor') && <div aria-label="Alert evidence" className="space-y-1">
        {visible.alert.finding.run_id && visible.alert.finding.run_id !== currentId && <Link className="underline" to={{ search: new URLSearchParams({ ...Object.fromEntries(params), run: visible.alert.finding.run_id, tab: 'history' }).toString(), hash: '#run-evidence' }}>Open historical run evidence</Link>}
        <p className="whitespace-pre-wrap break-words">{visible.alert.finding.quote || 'No saved quote.'}</p>
        {visible.alert.finding.comment_ref ? <Link className="underline" to={commentHref(params, visible.alert.finding.comment_ref)}>Open Alert comment</Link> : visible.alert.finding.source_kind === 'comment' && <p>Original comment evidence cannot be opened.</p>}
        {visible.alert.finding.comment_ref?.parent_id && visible.alert.finding.comment_ref.parent_version != null && <Link className="ml-3 underline" to={commentHref(params, { kind: 'monitor', video_id: videoId, comment_id: visible.alert.finding.comment_ref.parent_id, version: String(visible.alert.finding.comment_ref.parent_version) })}>Open parent comment</Link>}
      </div>}
    </section>}
    <Card><CardContent>
      <Tabs value={activeTab} onValueChange={onTabChange}>
        <TabsList className="h-auto max-w-full flex-wrap">{Object.entries(tabs).map(([key, title]) => <TabsTrigger key={key} value={key}>{title}</TabsTrigger>)}</TabsList>
        <TabsContent value="overview" className="space-y-3 pt-3">
          <p role="status">{catalog.isPending || (currentId && current.isPending) ? 'Loading analysis status…' : catalog.isError || current.isError ? 'Could not load current analysis.' : analysisStatus(catalog.data?.latest_run, run)}</p>
          {run && <div ref={metadata} className="space-y-1 text-sm">
            <p tabIndex={-1} data-field="title" className="focus:ring-2">Title: {run.video.title}</p>
            <p tabIndex={-1} data-field="description" className="whitespace-pre-wrap break-words focus:ring-2">Description: {run.video.description || '—'}</p>
          </div>}
        </TabsContent>
        <TabsContent value="transcript" className="space-y-3 pt-3">
          {transcripts.isPending && <p role="status">Loading saved subtitles…</p>}
          {transcripts.isError && <p role="alert">Could not load saved subtitles.</p>}
          {track ? <section aria-label="Collected subtitles" className="space-y-2">
            <label className="flex flex-wrap items-center gap-2 font-medium">Saved subtitles
              <select className="rounded-md border bg-background px-2 py-1" value={tracks.indexOf(track)} onChange={event => setTrackIndex(Number(event.target.value))}>
                {tracks.map((item, index) => <option key={index} value={index}>{({ auto: 'YouTube automatic', uploaded: 'YouTube uploaded', supadata_ai: 'Supadata AI', stt: 'Speech-to-text', unknown: 'Unknown source' })[item.kind]} · {item.lang}</option>)}
              </select>
            </label>
            <ol className="max-h-96 space-y-1 overflow-y-auto">{transcriptRows(track, `subtitles:${playerCapture}:${tracks.indexOf(track)}`, playerCapture)}</ol>
          </section> : transcripts.isSuccess && <p>No collected subtitles available.</p>}
          {savedMedia.isError && <p role="alert">Could not load saved media evidence.</p>}
          {savedMedia.isFetching && !savedMedia.data && <p role="status">Loading speech-to-text…</p>}
          {sttTrack && <section aria-label="Generated speech-to-text" className="space-y-2">
            <h3 className="font-semibold">Generated speech-to-text · {sttTrack.lang}</h3>
            {sttTrack.segments.length ? <ol className="max-h-96 space-y-1 overflow-y-auto">{transcriptRows(sttTrack, `stt:${savedMedia.data?.evidence.run_id}`, savedMedia.data?.evidence.capture)}</ol> : <p>Speech-to-text completed with no recognized speech.</p>}
          </section>}
          {items.some(item => item.kind === 'speech') && <section className="space-y-2">
            <h3 className="font-semibold">{run ? 'Transcript used in current analysis' : 'Transcript from saved media'}</h3>
            <ol aria-label="Transcript evidence" className="max-h-96 space-y-1 overflow-y-auto">{items.flatMap(item => item.kind === 'speech' ? [<li ref={speechId === item.id ? speech : undefined} key={item.id} tabIndex={speechId === item.id ? -1 : undefined} aria-current={speechId === item.id ? 'true' : undefined} className="rounded-md p-2 aria-current:bg-accent">
              <button type="button" className="text-left text-sm" onClick={() => selectSpeech(item.id, item.start)}>{formatTime(item.start)} · {item.text}</button>
            </li>] : [])}</ol>
          </section>}
        </TabsContent>
        <TabsContent value="comments" className="pt-3"><div ref={commentPanel} tabIndex={-1}>{comments}</div></TabsContent>
        {(['keyframes', 'ocr'] as const).map(section => {
          const entries = items.filter(item => section === 'ocr' ? item.kind === 'ocr' : item.kind === 'frame')
          const firstFrame = section === 'keyframes' ? entries.find(entry => entry.start != null) : undefined
          const preview = entries.find(entry => entry.id === selectedImage?.id) ?? firstFrame ?? (section === 'keyframes' ? entries[0] : undefined)
          const imageUrl = preview && evidenceRunId ? runImageUrl(videoId, evidenceRunId, preview.id) : undefined
          const mediaRunning = catalog.data?.latest_run?.status === 'running'
          const noMedia = !playerSrc && !!catalog.data && !mediaRunning
          return <TabsContent key={section} value={section} className="space-y-3 pt-3">
            {!run && savedMedia.isError && <p role="alert">Could not load saved media evidence.</p>}
            {!run && (catalog.isPending || savedMedia.isPending) && !savedMedia.isError && <p role="status">Loading saved media evidence…</p>}
            {section === 'keyframes' && !firstFrame && savedMedia.isSuccess && <p role="status">{mediaRunning ? 'Media processing is in progress. Keyframes become available after OCR finishes.' : noMedia ? 'No video file was collected. Only saved thumbnails can appear here.' : 'No keyframes have been published. Check Jobs for processing status.'}</p>}
            {preview && imageUrl && <div ref={visual} tabIndex={-1} aria-label="Selected image evidence" className="space-y-2 rounded-md border p-3 focus:ring-2">
              {failedImageUrl === imageUrl ? <p role="alert">Could not load the saved image.</p> : <img key={imageUrl} className="max-h-96 max-w-full object-contain" src={imageUrl} onError={() => setFailedImageUrl(imageUrl)} alt={preview.start == null ? 'Saved thumbnail' : `Saved frame at ${formatTime(preview.start)}`} />}
              {preview.kind === 'ocr' && <p className="whitespace-pre-wrap break-words">{preview.text}</p>}
            </div>}
            {entries.length ? <ul className="max-h-80 space-y-1 overflow-y-auto">{entries.map(entry => <li key={entry.id}><Button size="sm" variant="outline" className="h-auto max-w-full text-left whitespace-normal" aria-pressed={preview?.id === entry.id} onClick={() => { setFailedImageUrl(undefined); selectImage(entry.id) }}>{entry.start == null ? 'Thumbnail' : formatTime(entry.start)}{entry.kind === 'ocr' && ` · ${entry.text}`}</Button></li>)}</ul> : section === 'ocr' && !savedMedia.isFetching && !savedMedia.isError && <p>{evidenceRunId ? 'No text was recognized in this run.' : 'No saved OCR available.'}</p>}
          </TabsContent>
        })}
        <TabsContent value="history" className="space-y-3 pt-3">{history}</TabsContent>
      </Tabs>
    </CardContent></Card>
  </section>
}
