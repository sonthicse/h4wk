import { useId, useState } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation, useSearchParams } from 'react-router'
import { addMonitorChannel, catalogQueryKey, changeMonitorChannel, changeMonitorInterval, channelDetailQueryKey, channelQueryKey, getMonitorChannel, listCatalogVideos, listMonitorChannels, type MonitorSchedule, type MonitorScope } from '@/api/monitor'
import CollectForm from '@/components/CollectForm'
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
    <h2 className="text-lg font-semibold">Add channel</h2>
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

export default function MonitorPage() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const scope: MonitorScope = params.get('scope') === 'archived' ? 'archived' : 'monitored'
  const rawOffset = Number(params.get('offset'))
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0
  const selected = params.get('selected') ?? ''
  const list = useQuery({ queryKey: channelQueryKey(scope, offset), queryFn: () => listMonitorChannels(scope, offset), placeholderData: keepPreviousData })
  const detail = useQuery({ queryKey: channelDetailQueryKey(selected), queryFn: () => getMonitorChannel(selected), enabled: !!selected, refetchInterval: 15000 })
  const rawVideosOffset = Number(params.get('videoOffset'))
  const videosOffset = Number.isSafeInteger(rawVideosOffset) && rawVideosOffset >= 0 ? rawVideosOffset : 0
  const videos = useQuery({ queryKey: catalogQueryKey(selected || null, videosOffset), queryFn: () => listCatalogVideos(selected || null, videosOffset), placeholderData: keepPreviousData })

  function update(key: string, value: string, reset = false) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value); else next.delete(key)
    if (reset) { next.delete('offset'); next.delete('selected'); next.delete('videoOffset') }
    setParams(next)
  }

  return <div className="space-y-4">
    <h1 className="text-2xl font-semibold">Monitor</h1>
    <CollectForm />
    <AddChannelForm onAdded={(id) => {
      setParams((previous) => {
        const next = new URLSearchParams(previous)
        next.delete('scope')
        next.delete('offset')
        next.delete('videoOffset')
        next.set('selected', id)
        return next
      })
    }} />
    <div className="flex flex-wrap gap-2" aria-label="Channel scope">{scopes.map((item) => <Button key={item.value} size="sm" variant={scope === item.value ? 'default' : 'outline'} aria-pressed={scope === item.value} onClick={() => update('scope', item.value, true)}>{item.label}</Button>)}</div>
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(18rem,0.9fr)_minmax(0,1.4fr)]">
      <section aria-label="Channels" className="min-w-0 space-y-3">
        {list.isPending && <p className="text-sm">Loading channels…</p>}
        {list.error && <p role="alert" className="text-sm text-destructive">Could not load channels: {list.error.message}</p>}
        {list.data && <><p className="text-sm text-muted-foreground">{list.data.total} channels {list.isFetching && '· Refreshing…'}</p>
          {list.data.items.length === 0 && <p className="text-sm text-muted-foreground">No channels in this view.</p>}
          <div className="space-y-2">{list.data.items.map((channel) => <button key={channel.id} type="button" aria-pressed={selected === channel.id} className={`w-full rounded-md border p-3 text-left text-sm hover:bg-accent ${selected === channel.id ? 'border-primary bg-accent' : ''}`} onClick={() => { const next = new URLSearchParams(params); next.set('selected', channel.id); next.delete('videoOffset'); setParams(next) }}><span className="block break-all font-medium">{channel.id}</span><span className="text-muted-foreground">{channel.active ? 'Monitored' : 'Archived'}</span></button>)}</div>
          <div className="flex gap-2"><Button variant="outline" size="sm" disabled={offset === 0 || list.isPlaceholderData} onClick={() => update('offset', String(Math.max(0, offset - 50)))}>Previous</Button><Button variant="outline" size="sm" disabled={offset + 50 >= list.data.total || list.isPlaceholderData} onClick={() => update('offset', String(offset + 50))}>Next</Button></div></>}
      </section>
      <div className="min-w-0 space-y-4">
        <section aria-label="Channel details" className="min-w-0 rounded-md border p-4">
          {!selected && <p className="text-sm text-muted-foreground">Select a channel to view schedules and subscribers. All Videos are shown below.</p>}
          {selected && detail.isPending && <p className="text-sm">Loading channel…</p>}
          {selected && detail.error && <p role="alert" className="text-sm text-destructive">Could not load channel: {detail.error.message}</p>}
          {selected && detail.data && <div className="space-y-3 break-words text-sm"><h2 className="break-all text-xl font-semibold">{detail.data.id}</h2><p>Status: {detail.data.active ? 'Monitored' : 'Archived'}</p>
            <ChannelAction key={detail.data.id} id={detail.data.id} active={detail.data.active} />
            <h3 className="font-semibold">Subscribers</h3>{detail.data.subscribers ? <dl className="grid grid-cols-2 gap-2"><dt>Value</dt><dd>{detail.data.subscribers.value.toLocaleString()}</dd><dt>Source</dt><dd>{detail.data.subscribers.source}</dd><dt>Observed</dt><dd>{dateTime(detail.data.subscribers.observed_at)}</dd></dl> : <p>—</p>}
            <h3 className="font-semibold">Schedules</h3>{detail.data.schedules.length === 0 ? <p className="text-muted-foreground">No schedules available.</p> : <dl className="space-y-2">{detail.data.schedules.map((schedule) => <div key={schedule.kind} className="grid grid-cols-[minmax(7rem,1fr)_minmax(0,2fr)] gap-2 rounded border p-2"><dt className="font-medium">{scheduleLabels[schedule.kind]}</dt><dd>{interval(schedule.interval_seconds)} · {schedule.running ? 'Running' : detail.data?.active ? `Next ${dateTime(schedule.next_at)}` : 'Paused'}</dd><dd className="col-span-2"><ScheduleInterval key={`${detail.data!.id}:${schedule.kind}`} channelId={detail.data!.id} schedule={schedule} /></dd></div>)}</dl>}
            {detail.data.schedules.length > 0 && <p className="text-muted-foreground">Changing an interval keeps the next scheduled time. The new interval is used after the next sync finishes.</p>}
          </div>}
        </section>
        <section aria-label="Videos" className="min-w-0 rounded-md border p-4">
          <h2 className="text-xl font-semibold">{selected ? 'Channel Videos' : 'All Videos'}</h2>
          {videos.isPending && <p className="mt-3 text-sm">Loading videos…</p>}
          {videos.error && <p role="alert" className="mt-3 text-sm text-destructive">Could not load videos: {videos.error.message}</p>}
          {videos.data && <><p className="mt-2 text-sm text-muted-foreground">{videos.data.items.length} videos on this page {videos.isFetching && '· Refreshing…'}</p>{videos.data.items.length === 0 && <p className="mt-3 text-sm text-muted-foreground">No videos available.</p>}
            <ul className="mt-3 divide-y">{videos.data.items.map((video) => <li key={video.id} className="min-w-0 py-3"><Link className="font-medium underline-offset-4 hover:underline" to={`/videos/${encodeURIComponent(video.id)}?return=${encodeURIComponent(`${location.pathname}${location.search}`)}`}><span className="break-all">{video.title || video.id}</span></Link><p className="break-all text-sm text-muted-foreground">{video.published_at ? dateTime(video.published_at) : 'Publication date unavailable'} · ID: {video.id}</p></li>)}</ul>
            <div className="mt-3 flex gap-2"><Button variant="outline" size="sm" disabled={videosOffset === 0 || videos.isPlaceholderData} onClick={() => update('videoOffset', String(Math.max(0, videosOffset - 50)))}>Previous</Button><Button variant="outline" size="sm" disabled={videos.data.items.length < 50 || videos.isPlaceholderData} onClick={() => update('videoOffset', String(videosOffset + 50))}>Next</Button></div></>}
        </section>
      </div>
    </div>
  </div>
}
