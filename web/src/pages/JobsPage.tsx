import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { getJob, listJobsPage, type JobScope } from '@/api/jobs'
import { Button } from '@/components/ui/button'

const scopes: { value: JobScope; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'history', label: 'History' },
  { value: 'all', label: 'All Jobs' },
]
const statusLabel = (status: string) => ({ waiting: 'Pending', queued: 'Pending', done: 'Completed' })[status] ?? (status.charAt(0).toUpperCase() + status.slice(1))

export default function JobsPage() {
  const [params, setParams] = useSearchParams()
  const rawScope = params.get('scope')
  const scope: JobScope = rawScope === 'history' || rawScope === 'all' ? rawScope : 'active'
  const rawOffset = Number(params.get('offset'))
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0
  const selected = params.get('selected') ?? ''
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
        {selected && detail.data && <div className="space-y-3 break-words text-sm"><h2 className="text-xl font-semibold">Overview</h2><p className="break-all">Job ID: {detail.data.id}</p><p>Target: {detail.data.target}</p><p>Status: {statusLabel(detail.data.status)}</p><p>Current step: {detail.data.step || 'Not available'}</p><p>Progress: {detail.data.progress}%</p><p>Created: {detail.data.created_at}</p><p>Updated: {detail.data.updated_at}</p>{detail.data.error && <div><h3 className="font-semibold">Error</h3><p className="whitespace-pre-wrap">{detail.data.error}</p></div>}</div>}
      </section>
    </div>
  </div>
}
