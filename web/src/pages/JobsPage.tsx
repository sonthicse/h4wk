import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { getJob, getJobEvents, listJobsPage, type JobEventView, type JobScope } from '@/api/jobs'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const scopes: { value: JobScope; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'history', label: 'History' },
  { value: 'all', label: 'All Jobs' },
]
const statusLabel = (status: string) => ({ waiting: 'Pending', queued: 'Pending', done: 'Completed' })[status] ?? (status.charAt(0).toUpperCase() + status.slice(1))

const eventViews = ['tasks', 'logs', 'errors'] as const
const eventReason = {
  timeout: 'Timed out', rate_limited: 'Rate limited', quota_exceeded: 'Quota exceeded',
  provider_unavailable: 'Provider unavailable', invalid_response: 'Invalid response', unknown: 'Unknown error',
}

function JobEvents({ id, view, active }: { id: string; view: JobEventView; active: boolean }) {
  const events = useInfiniteQuery({
    queryKey: ['job-events', id, view],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam, signal }) => getJobEvents(id, view, pageParam, signal),
    getNextPageParam: (last) => last.next_before_id ?? undefined,
    refetchInterval: active ? 15000 : false,
  })
  const items = events.data?.pages.flatMap((page) => page.items) ?? []
  return <div className="space-y-3 text-sm">
    {events.isPending && <p role="status">Loading {view}…</p>}
    {events.isError && <div className="space-y-2"><p role="alert" className="text-destructive">Could not load {view}.</p><Button type="button" size="sm" variant="outline" onClick={() => void (events.isFetchNextPageError ? events.fetchNextPage() : events.refetch())}>Retry</Button></div>}
    {events.data && !items.length && <p className="text-muted-foreground">{view === 'errors' ? 'No recorded errors.' : 'No events recorded for this job.'}</p>}
    {!!items.length && <ul className="space-y-2">{items.map((event) => <li key={event.id} className="break-words rounded-md border p-3">
      <p className="font-medium">{statusLabel(event.step)} · {statusLabel(event.state)}{event.provider && ` · ${event.provider}`}</p>
      {event.error_code && <p>{eventReason[event.error_code]}</p>}
      <time dateTime={event.at} className="text-muted-foreground">{event.at}</time>
    </li>)}</ul>}
    {events.hasNextPage && <Button type="button" size="sm" variant="outline" disabled={events.isFetching} onClick={() => void events.fetchNextPage()}>Load older events</Button>}
  </div>
}

export default function JobsPage() {
  const [params, setParams] = useSearchParams()
  const rawScope = params.get('scope')
  const scope: JobScope = rawScope === 'history' || rawScope === 'all' ? rawScope : 'active'
  const rawOffset = Number(params.get('offset'))
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0
  const selected = params.get('selected') ?? ''
  const tab = params.get('tab')
  const view = tab === 'tasks' || tab === 'logs' || tab === 'errors' ? tab : 'overview'
  const list = useQuery({ queryKey: ['jobs-page', scope, offset], queryFn: () => listJobsPage(scope, offset), placeholderData: keepPreviousData, refetchInterval: 15000 })
  const detail = useQuery({ queryKey: ['job', selected], queryFn: () => getJob(selected), enabled: !!selected, refetchInterval: 15000 })

  function update(key: string, value: string, reset = false) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value); else next.delete(key)
    if (reset) { next.delete('offset'); next.delete('selected') }
    setParams(next)
  }

  return <div className="space-y-4"><h1 className="text-2xl font-semibold">Jobs</h1>
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(18rem,0.9fr)_minmax(0,1.4fr)]">
      <section aria-label="Job list" className="space-y-3">
        <div className="flex flex-wrap gap-2" aria-label="Job scope">{scopes.map((item) => <Button key={item.value} size="sm" variant={scope === item.value ? 'default' : 'outline'} aria-pressed={scope === item.value} onClick={() => update('scope', item.value, true)}>{item.label}</Button>)}</div>
        {list.isPending && <p className="text-sm">Loading jobs…</p>}
        {list.error && <p role="alert" className="text-sm text-destructive">Could not load jobs: {list.error.message}</p>}
        {list.data && <><p className="text-sm text-muted-foreground">{list.data.total} jobs {list.isFetching && '· Refreshing…'}</p>
          {list.data.items.length === 0 && <p className="text-sm text-muted-foreground">No jobs in this view.</p>}
          <div className="space-y-2">{list.data.items.map((job) => <button key={job.id} type="button" aria-pressed={selected === job.id} className={`w-full rounded-md border p-3 text-left text-sm hover:bg-accent ${selected === job.id ? 'border-primary bg-accent' : ''}`} onClick={() => update('selected', job.id)}><span className="block break-all font-medium">{job.target || job.id}</span><span className="text-muted-foreground">{statusLabel(job.status)} · {job.step || 'No current step'}</span></button>)}</div>
          <div className="flex gap-2"><Button variant="outline" size="sm" disabled={offset === 0 || list.isPlaceholderData} onClick={() => update('offset', String(Math.max(0, offset - 50)))}>Previous</Button><Button variant="outline" size="sm" disabled={offset + 50 >= list.data.total || list.isPlaceholderData} onClick={() => update('offset', String(offset + 50))}>Next</Button></div></>}
      </section>
      <section aria-label="Job details" className="min-w-0 rounded-md border p-4">
        {!selected && <p className="text-sm text-muted-foreground">Select a job to view its details.</p>}
        {selected && detail.isPending && <p className="text-sm">Loading job…</p>}
        {selected && detail.error && <p role="alert" className="text-sm text-destructive">Could not load job: {detail.error.message}</p>}
        {selected && detail.data && <Tabs value={view} onValueChange={(value) => update('tab', value === 'overview' ? '' : value)}>
          <TabsList className="h-auto max-w-full flex-wrap" aria-label="Job details">
            <TabsTrigger value="overview">Overview</TabsTrigger>
            {eventViews.map((tab) => <TabsTrigger key={tab} value={tab}>{statusLabel(tab)}</TabsTrigger>)}
          </TabsList>
          <TabsContent value="overview" className="space-y-3 break-words text-sm">
            <p className="break-all">Job ID: {detail.data.id}</p><p>Target: {detail.data.target}</p><p>Status: {statusLabel(detail.data.status)}</p><p>Current step: {detail.data.step || 'Not available'}</p><p>Progress: {detail.data.progress}%</p><p>Created: {detail.data.created_at}</p><p>Updated: {detail.data.updated_at}</p>
            {detail.data.status === 'failed' && <Button size="sm" variant="outline" onClick={() => update('tab', 'errors')}>View recorded errors</Button>}
          </TabsContent>
          {eventViews.map((tab) => <TabsContent key={tab} value={tab}>
            {view === tab && <JobEvents id={selected} view={tab} active={['waiting', 'queued', 'running'].includes(detail.data.status)} />}
          </TabsContent>)}
        </Tabs>}
      </section>
    </div>
  </div>
}
