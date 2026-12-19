import { motion, useReducedMotion } from 'motion/react'
import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useId, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { getJob, getJobEvents, listJobsPage, type JobEventView, type JobScope } from '@/api/jobs'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatVnDateTime } from '@/lib/format'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const scopes: { value: JobScope; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'history', label: 'History' },
  { value: 'all', label: 'All Jobs' },
]
const statusLabel = (status: string) => ({ waiting: 'Pending', queued: 'Pending', done: 'Completed' })[status] ?? (status.charAt(0).toUpperCase() + status.slice(1))

const operationNames: Record<string, string> = { collect: 'Collect', recollect: 'Recollect', analyze: 'Analyze', reanalyze: 'Reanalyze' }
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

function JobThumbnail({ videoId }: { videoId: string }) {
  const [failed, setFailed] = useState(false)
  return <span className="aspect-video w-16 shrink-0 overflow-hidden rounded bg-muted">
    {videoId && !failed && <img src={`/api/monitor/videos/${encodeURIComponent(videoId)}/thumbnail`} alt="" loading="lazy" className="size-full object-cover" onError={() => setFailed(true)} />}
  </span>
}

export default function JobsPage() {
  const [params, setParams] = useSearchParams()
  const filterId = useId()
  const reducedMotion = useReducedMotion()
  const animation = reducedMotion ? { duration: 0 } : { duration: 0.22 }
  const queueHeading = useRef<HTMLHeadingElement>(null)
  const opener = useRef<HTMLButtonElement>(null)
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
    if (reset || key === 'selected') next.delete('tab')
    setParams(next)
  }

  return <Card className="min-w-0">
    <CardHeader><CardTitle><h1 ref={queueHeading} tabIndex={-1}>Job queue</h1></CardTitle>
      <CardDescription>{list.data && !list.isPlaceholderData ? `${list.data.total} jobs` : 'Processing jobs'}</CardDescription>
    </CardHeader>
    <CardContent className="space-y-3">
      <div role="group" aria-label="Job scope" className="inline-flex flex-wrap gap-1 rounded-md border p-1">{scopes.map(item => <Button key={item.value} size="sm" variant="ghost" className="relative isolate aria-pressed:hover:bg-transparent" aria-pressed={scope === item.value} onClick={() => update('scope', item.value, true)}>{scope === item.value && <motion.span aria-hidden="true" layoutId={filterId} transition={animation} className="absolute inset-0 -z-10 rounded-md bg-accent" />}{item.label}</Button>)}</div>
      {(list.isPending || list.isPlaceholderData) && <p role="status" className="text-sm">Loading jobs…</p>}
      {list.error && <p role="alert" className="text-sm text-destructive">Could not load jobs: {list.error.message}</p>}
      {list.data && !list.isPlaceholderData && <>
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Job queue table">
          <Table className="min-w-[44rem]">
            <TableHeader><TableRow>{['Name', 'Type', 'Target', 'Status', 'Progress', 'Time (UTC+7)', 'Action'].map(title => <TableHead key={title} scope="col" className={title === 'Target' ? 'w-full' : undefined}>{title}</TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {list.data.items.length === 0 && <TableRow highlight={false}><TableCell colSpan={7} className="py-6 text-center text-muted-foreground">No jobs in this view.</TableCell></TableRow>}
              {list.data.items.map(job => {
                const name = operationNames[job.operation ?? ''] ?? (job.operation ? statusLabel(job.operation) : 'Job')
                const target = job.video_title || job.target || job.video_id || job.id
                const type = job.operation === 'analyze' || job.operation === 'reanalyze' ? 'Video analysis' : job.operation === 'collect' || job.operation === 'recollect' ? 'Data collection' : '—'
                return <TableRow key={job.id} data-state={selected === job.id ? 'selected' : undefined}>
                  <TableCell className="font-medium">{name}{job.step && <span className="block text-xs font-normal text-muted-foreground">{statusLabel(job.step)}</span>}</TableCell>
                  <TableCell className="w-px">{type}</TableCell>
                  <TableCell className="w-full whitespace-normal"><div className="flex min-w-48 items-center gap-2"><JobThumbnail key={job.video_id} videoId={job.video_id} /><span className="min-w-0 break-words">{target}</span></div></TableCell>
                  <TableCell><Badge variant={job.status === 'failed' ? 'destructive' : 'secondary'}>{statusLabel(job.status)}</Badge></TableCell>
                  <TableCell className="tabular-nums">{job.progress}%</TableCell>
                  <TableCell className="w-px"><time dateTime={job.created_at}>{formatVnDateTime(job.created_at)}</time></TableCell>
                  <TableCell><Button type="button" size="sm" variant="outline" aria-haspopup="dialog" aria-label={`View ${name} job for ${target}`} onClick={event => { opener.current = event.currentTarget; update('selected', job.id) }}>View</Button></TableCell>
                </TableRow>
              })}
            </TableBody>
          </Table>
        </div>
        {(offset > 0 || list.data.total > 50) && <div className="flex gap-2"><Button variant="outline" size="sm" disabled={offset === 0} onClick={() => update('offset', String(Math.max(0, offset - 50)))}>Previous</Button><Button variant="outline" size="sm" disabled={offset + 50 >= list.data.total} onClick={() => update('offset', String(offset + 50))}>Next</Button></div>}
      </>}
    </CardContent>
    <Sheet open={!!selected} onOpenChange={open => { if (!open) update('selected', '') }}>
      <SheetContent className="w-full! max-w-full! overflow-y-auto sm:max-w-lg!" onCloseAutoFocus={event => {
        event.preventDefault()
        const target = opener.current?.isConnected ? opener.current : queueHeading.current
        target?.focus()
      }}>
        <SheetHeader className="pr-12"><SheetTitle>Job details</SheetTitle><SheetDescription>Inspect job progress, tasks, logs, and errors.</SheetDescription></SheetHeader>
        <div className="px-4 pb-4">
        {selected && detail.isPending && <p className="text-sm">Loading job…</p>}
        {selected && detail.error && <p role="alert" className="text-sm text-destructive">Could not load job: {detail.error.message}</p>}
        {selected && detail.data && <Tabs value={view} onValueChange={(value) => update('tab', value === 'overview' ? '' : value)}>
          <TabsList className="h-auto max-w-full flex-wrap" aria-label="Job details">
            {(['overview', ...eventViews] as const).map(tab => <TabsTrigger key={tab} value={tab} className="isolate data-active:bg-transparent! data-active:shadow-none dark:data-active:border-transparent!">
              {view === tab && <motion.span aria-hidden="true" layoutId={`${filterId}-details`} transition={animation} className="absolute inset-0 -z-10 rounded-md bg-background shadow-sm dark:bg-input/30" />}
              {statusLabel(tab)}
            </TabsTrigger>)}
          </TabsList>
          <TabsContent value="overview" className="space-y-3 break-words text-sm">
            <p className="break-all">Job ID: {detail.data.id}</p><p>Target: {detail.data.target}</p>{detail.data.operation && <p>Operation: {statusLabel(detail.data.operation)}</p>}<p>Status: {statusLabel(detail.data.status)}</p><p>Current step: {detail.data.step || 'Not available'}</p><p>Progress: {detail.data.progress}%</p><p>Created: {formatVnDateTime(detail.data.created_at)}</p><p>Updated: {formatVnDateTime(detail.data.updated_at)}</p>
            {detail.data.capture && <p><Link className="underline" to={`/videos/${encodeURIComponent(detail.data.video_id)}/captures/${encodeURIComponent(detail.data.capture)}`}>Open capture and collection coverage</Link></p>}
            {detail.data.run_id && detail.data.status === 'done' && <p><Link className="underline" to={`/videos/${encodeURIComponent(detail.data.video_id)}?${new URLSearchParams({ run: detail.data.run_id, return: `/jobs?${params}` })}#run-evidence`}>Open analysis run</Link></p>}
            {detail.data.analysis_job_id && <p><Link className="underline" to={`/jobs?${new URLSearchParams({ scope: 'all', selected: detail.data.analysis_job_id })}`}>Open separate Analyze job</Link></p>}
            {detail.data.status === 'failed' && <Button size="sm" variant="outline" onClick={() => update('tab', 'errors')}>View recorded errors</Button>}
          </TabsContent>
          {eventViews.map((tab) => <TabsContent key={tab} value={tab}>
            {view === tab && <JobEvents id={selected} view={tab} active={['waiting', 'queued', 'running'].includes(detail.data.status)} />}
          </TabsContent>)}
        </Tabs>}
        </div>
      </SheetContent>
    </Sheet>
  </Card>
}
