import VideoMetrics from '@/components/video/VideoMetrics'
import { formatPublicationTime } from '@/lib/format'
import { useId, useRef, useState } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation, useSearchParams } from 'react-router'
import { addMonitorChannel, catalogQueryKey, changeMonitorChannel, changeMonitorInterval, channelDetailQueryKey, channelQueryKey, getMonitorChannel, getMonitorCommentQueue, listMonitorVideos, listMonitorChannels, type MonitorSchedule, type MonitorScope } from '@/api/monitor'
import CollectForm from '@/components/CollectForm'
import { ArrowRight, Clapperboard, Radio } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const scopes: { value: MonitorScope; label: string }[] = [
  { value: 'monitored', label: 'Monitored' },
  { value: 'archived', label: 'Archived' },
]
const scheduleLabels: Record<MonitorSchedule['kind'], string> = {
  new_videos: 'New videos', comments: 'Comments', statistics: 'Statistics',
}
const dateTime = (value: string) => new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh' }).format(new Date(value))
const interval = (seconds: number) => seconds % 86400 === 0 ? `${seconds / 86400} days` : seconds % 3600 === 0 ? `${seconds / 3600} hours` : seconds % 60 === 0 ? `${seconds / 60} minutes` : `${seconds} seconds`

function ScheduleInterval({ channelId, schedule }: { channelId: string; schedule: MonitorSchedule }) {
  const id = useId()
  const client = useQueryClient()
  const [draft, setDraft] = useState<string | null>(null)
  const value = draft ?? String(schedule.interval_seconds)
  const seconds = Number(value)
  const valid = Number.isInteger(seconds) && seconds >= 1 && seconds <= 2 ** 31 - 1
  const change = useMutation({
    mutationFn: (value: number) => changeMonitorInterval(channelId, schedule.kind, value),
    onSuccess: async (_, saved) => {
      client.setQueryData<Awaited<ReturnType<typeof getMonitorChannel>>>(channelDetailQueryKey(channelId), (detail) => detail && ({
        ...detail, schedules: detail.schedules.map((item) => item.kind === schedule.kind ? { ...item, interval_seconds: saved } : item),
      }))
      setDraft(null)
      await client.invalidateQueries({ queryKey: channelDetailQueryKey(channelId) })
    },
  })
  return <form className="space-y-2" onSubmit={(event) => {
    event.preventDefault()
    if (valid && seconds !== schedule.interval_seconds && !change.isPending) change.mutate(seconds)
  }}>
    <div className="flex flex-wrap items-end gap-2">
      <div className="space-y-1">
        <Label htmlFor={id}>{scheduleLabels[schedule.kind]} interval (seconds)</Label>
        <Input id={id} className="w-36" type="number" required min={1} max={2 ** 31 - 1} step={1} value={value} disabled={change.isPending} onChange={(event) => {
          change.reset()
          setDraft(event.target.value)
        }} />
      </div>
      <Button type="submit" size="sm" variant="outline" disabled={!valid || seconds === schedule.interval_seconds || change.isPending}>{change.isPending ? 'Saving…' : 'Save interval'}</Button>
    </div>
    {change.isError && <p role="alert" className="text-destructive">{change.error.message}</p>}
    {change.isSuccess && <p role="status">Interval saved.</p>}
  </form>
}

function AddChannelForm({ onAdded }: { onAdded: (id: string) => void }) {
  const [url, setUrl] = useState('')
  const [initial, setInitial] = useState('10')
  const client = useQueryClient()
  const count = Number(initial)
  const valid = !!url.trim() && initial !== '' && Number.isInteger(count) && count >= 0 && count <= 100
  const add = useMutation({
    mutationFn: () => addMonitorChannel({ url: url.trim(), initial_videos: count }),
    onSuccess: async (channel) => {
      setUrl('')
      onAdded(channel.id)
      await client.invalidateQueries({ queryKey: ['monitor-channels'] })
    },
  })
  return <form className="space-y-2 rounded-md border p-4" onSubmit={(event) => {
    event.preventDefault()
    if (valid && !add.isPending) add.mutate()
  }}>

    <div className="flex flex-wrap items-end gap-2">
      <div className="min-w-0 flex-1 space-y-1">
        <Label htmlFor="monitor-channel-input">YouTube channel ID or /channel/ URL</Label>
        <Input id="monitor-channel-input" required maxLength={2048} value={url} disabled={add.isPending} onChange={(event) => { add.reset(); setUrl(event.target.value) }} />
      </div>
      <div className="space-y-1">
        <Label htmlFor="monitor-initial-videos">Initial videos</Label>
        <Input id="monitor-initial-videos" className="w-32" type="number" required min={0} max={100} step={1} value={initial} disabled={add.isPending} onChange={(event) => setInitial(event.target.value)} />
      </div>
      <Button type="submit" disabled={!valid || add.isPending}>{add.isPending ? 'Adding…' : 'Add channel'}</Button>
    </div>
    <p className="text-sm text-muted-foreground">Initial videos are queued when the first New videos sync runs. Adding a channel does not collect now.</p>
    {add.isError && <p role="alert" className="text-sm text-destructive">{add.error.message}</p>}
    {add.isSuccess && <p role="status" className="text-sm">Channel added to Monitor.</p>}
  </form>
}

function ChannelAction({ id, active }: { id: string; active: boolean }) {
  const client = useQueryClient()
  const change = useMutation({
    mutationFn: (action: 'archive' | 'restore') => changeMonitorChannel(id, action),
    onSuccess: () => Promise.all([
      client.invalidateQueries({ queryKey: ['monitor-channels'] }),
      client.invalidateQueries({ queryKey: channelDetailQueryKey(id) }),
    ]),
  })
  return <div className="space-y-2">
    <Button type="button" size="sm" variant="outline" disabled={change.isPending} onClick={() => {
      const message = active ? 'Archive this channel and pause its schedules? Saved data will be kept.' : 'Restore this channel and resume its schedules?'
      if (window.confirm(message)) change.mutate(active ? 'archive' : 'restore')
    }}>{change.isPending ? 'Saving…' : active ? 'Archive channel' : 'Restore channel'}</Button>
    {change.isError && <p role="alert" className="text-destructive">{change.error.message}</p>}
    {change.isSuccess && <p role="status">{change.variables === 'archive' ? 'Channel archived.' : 'Channel restored.'}</p>}
  </div>
}

function CommentQueue() {
  const queue = useQuery({ queryKey: ['monitor-comment-queue'], queryFn: getMonitorCommentQueue, refetchInterval: 15000 })
  const value = queue.data
  return <section aria-label="Comment analysis" className="space-y-2 rounded-md border p-4 text-sm">
    <h2 className="text-lg font-semibold">Comment analysis</h2>
    {queue.isPending && <p role="status">Loading comment queue…</p>}
    {queue.isError && <p role="alert">Could not refresh the comment queue.</p>}
    {value && <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
      <dt>Pending</dt><dd>{value.pending === 0 ? '0 · Queue empty' : value.pending.toLocaleString()}</dd>
      <dt>AI providers</dt><dd>{value.provider_state === 'disabled' ? 'No AI provider enabled' : value.provider_state === 'paused' ? 'Enabled providers temporarily paused' : 'Ready'}</dd>
      <dt>Last processed</dt><dd>{value.last_processed_at ? dateTime(value.last_processed_at) : '—'}</dd>
      <dt>Last error</dt><dd>{value.last_error_at ? `${dateTime(value.last_error_at)} · ${value.last_error}` : '—'}</dd>
    </dl>}
  </section>
}

function MonitorImage({ src, channel = false }: { src?: string; channel?: boolean }) {
  const [failed, setFailed] = useState(false)
  const Icon = channel ? Radio : Clapperboard
  return <span className={`grid shrink-0 place-items-center overflow-hidden bg-muted ${channel ? 'size-12 rounded-full' : 'aspect-video w-20 rounded-md sm:w-28'}`}>
    {src && !failed ? <img src={src} alt="" loading="lazy" referrerPolicy="no-referrer" className="size-full object-cover" onError={() => setFailed(true)} /> : <Icon aria-hidden="true" className="size-4 text-muted-foreground" />}
  </span>
}

function channelAvatar(url?: string | null) {
  if (!url) return undefined
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' && !parsed.username && !parsed.password && !parsed.port && /^(?:yt3\.googleusercontent\.com|yt3\.ggpht\.com|yt3\.ytimg\.com)$/.test(parsed.hostname) ? parsed.href : undefined
  } catch { return undefined }
}

export default function MonitorPage() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const scope: MonitorScope = params.get('scope') === 'archived' ? 'archived' : 'monitored'
  const rawOffset = Number(params.get('offset'))
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0
  const selected = params.get('selected') ?? ''
  const channelSearch = params.get('q') ?? ''
  const videoSearch = params.get('videoQ') ?? ''
  const addChannel = useRef<HTMLDetailsElement>(null)
  const list = useQuery({ queryKey: channelQueryKey(scope, offset, channelSearch), queryFn: () => listMonitorChannels(scope, offset, channelSearch), placeholderData: keepPreviousData, refetchInterval: 15000 })
  const detail = useQuery({ queryKey: channelDetailQueryKey(selected), queryFn: () => getMonitorChannel(selected), enabled: !!selected, refetchInterval: 15000 })
  const rawVideosOffset = Number(params.get('videoOffset'))
  const videosOffset = Number.isSafeInteger(rawVideosOffset) && rawVideosOffset >= 0 ? rawVideosOffset : 0
  const videos = useQuery({ queryKey: catalogQueryKey(selected || null, videosOffset, videoSearch), queryFn: () => listMonitorVideos(selected || null, videosOffset, videoSearch), placeholderData: keepPreviousData, refetchInterval: 15000 })

  function update(key: string, value: string, reset: string[] = []) {
    setParams(previous => {
      const next = new URLSearchParams(previous)
      if (value) next.set(key, value); else next.delete(key)
      reset.forEach(field => next.delete(field))
      return next
    }, { replace: key === 'q' || key === 'videoQ' })
  }
  const channel = detail.data
  const number = (value?: number | null) => value?.toLocaleString() ?? '—'
  const videoStatus = { pending: 'Pending', confirmed: 'Confirmed', false_positive: 'False positive', needs_evidence: 'Needs evidence' }

  return <div className="space-y-3">
    <h1 className="sr-only">Monitor</h1>
    <div className="grid items-start gap-3 lg:grid-cols-[24rem_minmax(0,1fr)] xl:grid-cols-[27rem_minmax(0,1fr)]">
      <Card className="min-w-0" aria-label="Channels">
        <CardHeader><CardTitle>Channels</CardTitle><CardDescription>{list.data && !list.isPlaceholderData ? `${list.data.total} ${channelSearch ? 'matching channels' : scope}` : 'Monitor channels'}</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-1" role="group" aria-label="Channel scope">{scopes.map(item => <Button key={item.value} size="sm" variant={scope === item.value ? 'secondary' : 'outline'} aria-pressed={scope === item.value} onClick={() => update('scope', item.value, ['offset', 'selected', 'videoOffset', 'videoQ'])}>{item.label}</Button>)}</div>
          <Input aria-label="Search channels" type="search" maxLength={200} placeholder="Search channels…" value={channelSearch} onChange={event => update('q', event.target.value, ['offset'])} />
          <details ref={addChannel}>
            <summary className="cursor-pointer rounded-md border p-2 text-center text-sm font-medium">Add channel</summary>
            <AddChannelForm onAdded={id => {
              if (addChannel.current) addChannel.current.open = false
              update('selected', id, ['scope', 'offset', 'q', 'videoOffset', 'videoQ'])
            }} />
          </details>
          <Button className="w-full" size="sm" variant={selected ? 'outline' : 'secondary'} aria-pressed={!selected} onClick={() => update('selected', '', ['videoOffset', 'videoQ'])}>All Videos</Button>
          {(list.isPending || list.isPlaceholderData) && <p role="status" className="text-sm">Loading channels…</p>}
          {list.error && <p role="alert" className="text-sm text-destructive">Could not load channels: {list.error.message}</p>}
          {list.data && !list.isPlaceholderData && <>
            {list.data.items.length === 0 && <p className="text-sm text-muted-foreground">No matching channels.</p>}
            <div className="max-h-[65vh] space-y-2 overflow-y-auto p-0.5">{list.data.items.map(item => <button key={item.id} type="button" aria-pressed={selected === item.id} className={`w-full space-y-1 rounded-md border p-2 text-left text-sm hover:bg-accent ${selected === item.id ? 'border-primary bg-accent' : ''}`} onClick={() => update('selected', item.id, ['videoOffset', 'videoQ'])}>
              <span className="flex items-center justify-between gap-3">
                <span className="min-w-0 space-y-1">
              <span className="block break-words font-semibold">{item.title || item.id}</span>
              {item.handle && <span className="block break-words text-xs text-muted-foreground">{item.handle}</span>}
              <span className="block text-xs text-muted-foreground">{number(item.subscriber_count)} subscribers · {number(item.workspace_videos)} videos</span>
                </span>
                <MonitorImage key={item.avatar_url ?? item.id} src={channelAvatar(item.avatar_url)} channel />
              </span>
            </button>)}</div>
            {(offset > 0 || list.data.total > 50) && <div className="flex flex-wrap gap-2"><Button variant="outline" size="sm" disabled={offset === 0} onClick={() => update('offset', String(Math.max(0, offset - 50)))}>Previous</Button><Button variant="outline" size="sm" disabled={offset + 50 >= list.data.total} onClick={() => update('offset', String(offset + 50))}>Next</Button></div>}
          </>}
        </CardContent>
      </Card>
      <div className="min-w-0 space-y-3">
        {selected && <Card className="min-w-0" aria-label="Channel details">
          <CardHeader><CardTitle className="break-words">{channel?.title || selected}</CardTitle>
            {channel?.description && <CardDescription className="break-words">{channel.description}</CardDescription>}
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            {detail.isPending && <p role="status">Loading channel…</p>}
            {detail.error && <p role="alert" className="text-destructive">Could not load channel: {detail.error.message}</p>}
            {channel && <>
              <dl className="flex flex-wrap gap-x-6 gap-y-2 border-y py-3">
                <div><dt className="text-muted-foreground">Handle</dt><dd>{channel.handle || '—'}</dd></div>
                <div><dt className="text-muted-foreground">Subscribers</dt><dd title={channel.subscribers ? `${channel.subscribers.source} · ${dateTime(channel.subscribers.observed_at)}` : undefined}>{number(channel.subscriber_count)}</dd></div>
                <div><dt className="text-muted-foreground">Videos in workspace</dt><dd>{number(channel.workspace_videos)}</dd></div>
                <div><dt className="text-muted-foreground">Joined</dt><dd>{channel.joined_at ? dateTime(channel.joined_at) : '—'}</dd></div>
                <div><dt className="text-muted-foreground">Source</dt><dd>{channel.metadata_source || '—'}</dd></div>
              </dl>
              <ChannelAction key={channel.id} id={channel.id} active={channel.active} />
              <details key={channel.id}>
                <summary className="cursor-pointer font-medium">Sync schedules ({channel.schedules.length})</summary>
                {channel.schedules.length === 0 ? <p className="text-muted-foreground">No schedules available.</p> : <ul className="mt-2 grid gap-2 xl:grid-cols-3">{channel.schedules.map(schedule => <li key={schedule.kind} className="space-y-2 rounded-md border p-2"><p className="font-medium">{scheduleLabels[schedule.kind]}</p><p className="text-muted-foreground">{interval(schedule.interval_seconds)} · {schedule.running ? 'Running' : channel.active ? `Next ${dateTime(schedule.next_at)}` : 'Paused'}</p><ScheduleInterval channelId={channel.id} schedule={schedule} /></li>)}</ul>}
              </details>
            </>}
          </CardContent>
        </Card>}
        <Card className="min-w-0" aria-label="Videos">
          <CardHeader><CardTitle>{selected ? 'Videos' : 'All Videos'}</CardTitle><CardDescription>{videos.data && !videos.isPlaceholderData ? `${videos.data.total} matching videos` : 'Browse videos in this workspace'}</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <Input aria-label="Search videos" type="search" maxLength={200} placeholder="Search videos…" value={videoSearch} onChange={event => update('videoQ', event.target.value, ['videoOffset'])} />
            {(videos.isPending || videos.isPlaceholderData) && <p role="status" className="text-sm">Loading videos…</p>}
            {videos.error && <p role="alert" className="text-sm text-destructive">Could not load videos: {videos.error.message}</p>}
            {videos.data && !videos.isPlaceholderData && <>
              {videos.data.items.length === 0 && <p className="text-sm text-muted-foreground">No matching videos.</p>}
              <ul className="space-y-2">{videos.data.items.map(video => <li key={video.id} className="rounded-md border p-3">
                <Link className="flex items-center justify-between gap-3 text-sm hover:underline" to={`/videos/${encodeURIComponent(video.id)}?return=${encodeURIComponent(location.pathname + location.search)}`}>
                  <MonitorImage src={`/api/monitor/videos/${encodeURIComponent(video.id)}/thumbnail`} />
                  <span className="min-w-0 flex-1"><span className="block break-words font-semibold">{video.title || video.id}</span><span className="mt-1 flex flex-wrap items-center gap-2 text-muted-foreground">{video.published_at ? <time dateTime={video.published_at} title="Publication date from the source · UTC+7">Published {formatPublicationTime(video.published_at)}</time> : 'Publication time unavailable'}<Badge variant="outline">{video.alert_status ? videoStatus[video.alert_status] : 'No alert'}</Badge></span></span><ArrowRight className="size-4 shrink-0" aria-hidden="true" />
                </Link>
                <div className="mt-2"><VideoMetrics values={Object.fromEntries(Object.entries(video.statistics).map(([key, metric]) => [key, metric.value]))} /></div>
              </li>)}</ul>
              {(videosOffset > 0 || videos.data.total > 50) && <div className="flex gap-2"><Button variant="outline" size="sm" disabled={videosOffset === 0} onClick={() => update('videoOffset', String(Math.max(0, videosOffset - 50)))}>Previous</Button><Button variant="outline" size="sm" disabled={videosOffset + 50 >= videos.data.total} onClick={() => update('videoOffset', String(videosOffset + 50))}>Next</Button></div>}
            </>}
          </CardContent>
        </Card>
        <CollectForm />
        <details><summary className="cursor-pointer text-sm">Comment analysis</summary><CommentQueue /></details>
      </div>
    </div>
  </div>
}
