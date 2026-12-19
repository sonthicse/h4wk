import { motion, useReducedMotion } from 'motion/react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router'
import { decideAlert, getAlert, getAlertPreview, listAlerts, markFinding, type Alert, type AlertFilters, type AlertStatus, type Severity } from '@/api/alerts'
import { ApiError } from '@/api/client'
import { getAlertDashboard } from '@/api/dashboard'
import { captureFileUrl, getVideoCatalog } from '@/api/videos'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { formatPublicationTime } from '@/lib/format'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

const statuses = ['pending', 'confirmed', 'false_positive', 'needs_evidence'] as const
const statusesLabel = { pending: 'Pending', confirmed: 'Confirmed', false_positive: 'False positive', needs_evidence: 'Needs evidence' }


const label = (value: string | null) => value ? value.replaceAll('_', ' ') : 'No effective findings'
const inputClass = 'w-full rounded-md border bg-background px-3 py-2 text-sm'

function evidenceText(finding: Alert['findings'][number]['finding']) {
  if (finding.quote) return finding.quote
  // Finding cũ có thể lưu mã băm thay cho nội dung hiển thị.
  if (finding.content === finding.location && /^[a-f0-9]{64}$/.test(finding.content)) {
    return 'No content available.'
  }
  return finding.content || 'No content available.'
}

function saveAlertScroll(url: string) {
  try {
    sessionStorage.setItem('alerts-scroll', JSON.stringify({ url, y: window.scrollY }))
  } catch { /* Không chặn điều hướng khi storage không khả dụng. */ }
}

function AlertDetail({ alert, title, published }: { alert: Alert; title?: string | null; published?: string | null }) {
  const location = useLocation()
  const params = new URLSearchParams(location.search)
  params.set('selected', alert.video_id)
  const back = `${location.pathname}?${params}`
  const videoHref = `/videos/${encodeURIComponent(alert.video_id)}`
  const overviewHref = `${videoHref}?${new URLSearchParams({ return: back })}`
  const client = useQueryClient()
  const [note, setNote] = useState('')
  const [message, setMessage] = useState('')
  const mutation = useMutation({
    mutationFn: (action: { status: Exclude<AlertStatus, 'pending'> } | { key: string; falsePositive: boolean }) =>
      'status' in action
        ? decideAlert(alert.video_id, { expected_version: alert.version, status: action.status, note })
        : markFinding(alert.video_id, action.key, { expected_version: alert.version, false_positive: action.falsePositive }),
    onSuccess: (updated) => {
      client.setQueryData(['alert', updated.video_id], updated)
      client.invalidateQueries({ queryKey: ['alerts'] })
      client.invalidateQueries({ queryKey: ['dashboard', 'alerts'] })
      setMessage('Saved.')
      setNote('')
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        setMessage('This alert changed. The latest version is being loaded; review it before trying again.')
        client.invalidateQueries({ queryKey: ['alert', alert.video_id] })
        client.invalidateQueries({ queryKey: ['alerts'] })
        client.invalidateQueries({ queryKey: ['dashboard', 'alerts'] })
      } else setMessage(error.message)
    },
  })
  const detail = useQuery({ queryKey: ['alert', alert.video_id], queryFn: () => getAlert(alert.video_id) })
  const analysis = useQuery({ queryKey: ['video-catalog', alert.video_id, 0, 0], queryFn: () => getVideoCatalog(alert.video_id, 0, 0), refetchInterval: 15000 })
  const preview = useQuery({ queryKey: ['alert-preview', alert.video_id], queryFn: () => getAlertPreview(alert.video_id) })
  const image = preview.data?.thumbnail ? captureFileUrl(alert.video_id, preview.data.capture, preview.data.thumbnail) : null
  const disabled = mutation.isPending || detail.isFetching || detail.isError

  return <div className="space-y-4">
    <div className="space-y-2">
      <h2 className="break-words text-xl font-semibold">{preview.data?.title || title || alert.video_id}</h2>
      <p className="text-sm text-muted-foreground">{[preview.data?.channel, published && formatPublicationTime(published), `${alert.findings.length} findings`].filter(Boolean).join(' · ')}</p>
      <div className="flex flex-wrap gap-2"><Badge variant="outline">{statusesLabel[alert.status]}</Badge>{alert.severity && <Badge variant="secondary" className="capitalize">{alert.severity}</Badge>}</div>
    </div>
    <div className="grid aspect-video place-items-center overflow-hidden rounded-md bg-muted text-sm text-muted-foreground">
      {image ? <img src={image} alt="" className="size-full object-contain" /> : preview.isPending ? 'Loading preview…' : 'No saved preview available.'}
    </div>
    <Button asChild variant="outline" size="sm"><Link to={overviewHref} onClick={() => saveAlertScroll(back)}>Open video</Link></Button>
    <section className="space-y-2 border-t pt-3" aria-label="Review alert">
      <div className="grid gap-2 sm:grid-cols-3">{(['confirmed', 'false_positive', 'needs_evidence'] as const).map((status) => <Button key={status} variant={status === 'confirmed' ? 'default' : 'outline'} disabled={disabled} onClick={() => { setMessage(''); mutation.mutate({ status }) }}>{status === 'confirmed' ? 'Confirm' : statusesLabel[status]}</Button>)}</div>
      {message && <p role="status" className="text-sm">{message}</p>}
      <details><summary className="cursor-pointer text-sm">Review note</summary>
        <textarea aria-label="Review note" value={note} onChange={(event) => setNote(event.target.value)} className={`${inputClass} mt-2`} rows={3} />
      </details>
    </section>
    <details className="space-y-3"><summary className="cursor-pointer font-semibold">Evidence</summary>
      {alert.findings.length === 0 ? <p className="text-sm text-muted-foreground">No current findings. Previous review decisions are kept below.</p> : alert.findings.every(f => f.false_positive) && <p className="text-sm text-muted-foreground">All current findings are marked false positive.</p>}
      {analysis.data?.latest_run?.status === 'failed' && <p role="status" className="text-sm text-destructive">Latest video analysis failed. Previously saved findings and decisions are unchanged.</p>}
      <Link to={overviewHref} onClick={() => saveAlertScroll(back)} className="text-sm underline">Check video analysis status</Link>
      {alert.findings.map(({ key, finding, false_positive }) => <div key={key} className="space-y-2 rounded-md border p-3">
        <div className="flex flex-wrap gap-2"><Badge variant="outline">{finding.source_kind}</Badge><Badge variant="outline">{finding.severity}</Badge>{false_positive && <Badge variant="secondary">False positive</Badge>}</div>
        <p className="whitespace-pre-wrap break-words text-sm">{evidenceText(finding)}</p>
        <p className="break-all text-xs text-muted-foreground">{finding.category} · {finding.entity ?? 'No entity'} · {finding.source_id} · {finding.location}</p>
        {finding.comment_ref ? <Button asChild size="sm" variant="outline" className="mr-2"><Link to={`${videoHref}?${new URLSearchParams({
          return: back,
          comment_id: finding.comment_ref.comment_id,
          evidence_video_id: finding.comment_ref.video_id,
          version: finding.comment_ref.version,
          kind: finding.comment_ref.kind,
          ...(finding.comment_ref.parent_id != null && { parent_id: finding.comment_ref.parent_id }),
          ...(finding.comment_ref.parent_version != null && { parent_version: String(finding.comment_ref.parent_version) }),
        })}`} onClick={() => saveAlertScroll(back)}>Open Comment</Link></Button> : finding.source_kind === 'comment' && <p className="text-sm text-muted-foreground">Original comment evidence cannot be opened.</p>}
        <Button size="sm" variant="outline" disabled={disabled} onClick={() => { setMessage(''); mutation.mutate({ key, falsePositive: !false_positive }) }}>{false_positive ? 'Undo false positive' : 'Mark false positive'}</Button>
      </div>)}
    </details>
    <details className="space-y-2"><summary className="cursor-pointer font-semibold">Decision history</summary>
      {alert.decisions.length === 0 ? <p className="text-sm text-muted-foreground">No decisions yet.</p> : alert.decisions.map((decision, index) => <div key={index} className="rounded-md border p-3 text-sm"><p>{label(decision.status)} · {label(decision.severity)} · {decision.by} · {decision.at}</p><p className="whitespace-pre-wrap">{decision.note}</p></div>)}
    </details>
  </div>
}

export default function AlertsPage() {
  const [params, setParams] = useSearchParams()
  const filterId = useId()
  const reducedMotion = useReducedMotion()
  const animation = reducedMotion ? { duration: 0 } : { duration: 0.22 }
  const location = useLocation()
  const q = params.get('q') ?? ''
  const status = (params.get('status') ?? '') as AlertFilters['status']
  const severity = (params.get('severity') ?? '') as AlertFilters['severity']
  const rawOffset = Number(params.get('offset'))
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0
  const sort = params.get('sort') === 'newest' ? 'newest' : 'priority'
  const filters = { q, status, severity, offset, sort } as const
  const list = useQuery({ queryKey: ['alerts', filters], queryFn: () => listAlerts(filters), placeholderData: keepPreviousData })
  const counts = useQuery({ queryKey: ['dashboard', 'alerts'], queryFn: getAlertDashboard, refetchInterval: 5000 })
  const selected = params.get('selected') || (!list.isPlaceholderData ? list.data?.items[0]?.video_id : undefined) || ''
  const selectedItem = list.data?.items.find(item => item.video_id === selected)
  const detail = useQuery({ queryKey: ['alert', selected], queryFn: () => getAlert(selected), enabled: !!selected })
  useEffect(() => {
    if (list.isPending || (selected && detail.isPending)) return
    try {
      const saved = sessionStorage.getItem('alerts-scroll')
      if (!saved) return
      const position = JSON.parse(saved) as { url: string; y: number }
      if (position.url === location.pathname + location.search && Number.isFinite(position.y)) {
        window.scrollTo(0, position.y)
      }
      sessionStorage.removeItem('alerts-scroll')
    } catch { /* Cuộn vẫn hoạt động nếu storage bị chặn. */ }
  }, [list.isPending, detail.isPending, selected, location.pathname, location.search])
  function update(key: string, value: string, reset = false) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value); else next.delete(key)
    if (reset) next.delete('offset')
    if (reset || key === 'offset') next.delete('selected')
    setParams(next, { replace: key === 'q' })
  }
  const totals = counts.data?.by_status
  return <div className="space-y-3">
    <h1 className="sr-only">Alerts</h1>
    <div role="group" aria-label="Alert status" className="inline-flex flex-wrap gap-1 rounded-lg border bg-card p-1">
      {(['', ...statuses] as const).map(tab => {
        const count = tab ? totals?.[tab] : totals && Object.values(totals).reduce((sum, n) => sum + n, 0)
        return <Button key={tab} size="sm" variant="ghost" className="relative isolate aria-pressed:hover:bg-transparent" aria-pressed={status === tab} onClick={() => update('status', tab, true)}>
          {status === tab && <motion.span aria-hidden="true" layoutId={filterId} transition={animation} className="absolute inset-0 -z-10 rounded-md bg-accent" />}
          {tab ? statusesLabel[tab] : 'All alerts'}{count != null && <Badge variant="outline">{count}</Badge>}
        </Button>
      })}
    </div>
    <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <Card className="min-w-0" aria-label="Alert queue">
        <CardHeader><CardTitle>Alert queue</CardTitle><CardDescription>{list.data && !list.isPlaceholderData ? `${list.data.total} matching alerts` : 'Browse alerts for review'}</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <input aria-label="Search alerts" type="search" className={`${inputClass} min-w-32 flex-1`} value={q} onChange={(e) => update('q', e.target.value, true)} placeholder="Search by video title or ID…" />
            <select aria-label="Sort alerts" className={`${inputClass} w-auto max-w-full`} value={sort} onChange={(e) => update('sort', e.target.value, true)}><option value="priority">Priority</option><option value="newest">Newest video</option></select>
            <select aria-label="Filter by severity" className={`${inputClass} w-auto max-w-full capitalize`} value={severity} onChange={(e) => update('severity', e.target.value, true)}><option value="">All severities</option>{(['critical', 'high', 'medium', 'low'] as Severity[]).map(s => <option key={s} value={s}>{label(s)}</option>)}</select>
          </div>
          {(list.isPending || list.isPlaceholderData) && <p role="status" className="text-sm">Loading alerts…</p>}
          {list.error && <p role="alert" className="text-sm text-destructive">Could not load alerts: {list.error.message}</p>}
          {list.data && !list.isPlaceholderData && <>
            {list.data.items.length === 0 && <p className="text-sm text-muted-foreground">No alerts match these filters.</p>}
            <div className="max-h-[60vh] space-y-2 overflow-y-auto p-0.5" key={`${q}:${status}:${severity}:${sort}:${offset}`}>
              {list.data.items.map(item => <button key={item.video_id} type="button" aria-pressed={selected === item.video_id} className={`w-full space-y-1 rounded-md border p-3 text-left text-sm hover:bg-accent ${selected === item.video_id ? 'border-primary bg-accent' : ''}`} onClick={() => update('selected', item.video_id)}>
                <div className="flex justify-between gap-2"><span className="min-w-0 break-words font-semibold">{item.title || item.video_id}</span>{item.published_at && <span className="text-right text-xs text-muted-foreground">{formatPublicationTime(item.published_at)}</span>}</div>
                <div className="flex flex-wrap items-center justify-between gap-2"><span className="text-muted-foreground">{item.finding_count} findings</span><div className="flex flex-wrap gap-1">{item.severity && <Badge variant="secondary" className="capitalize">{item.severity}</Badge>}<Badge variant="outline">{statusesLabel[item.status]}</Badge></div></div>
              </button>)}
            </div>
            {(offset > 0 || list.data.total > 20) && <div className="flex gap-2"><Button variant="outline" size="sm" disabled={offset === 0} onClick={() => update('offset', String(Math.max(0, offset - 20)))}>Previous</Button><Button variant="outline" size="sm" disabled={offset + 20 >= list.data.total} onClick={() => update('offset', String(offset + 20))}>Next</Button></div>}
          </>}
        </CardContent>
      </Card>
      <Card className="min-w-0" aria-label="Alert preview">
        <CardHeader><CardTitle>Preview</CardTitle><CardDescription>Summary of the selected alert</CardDescription></CardHeader>
        <CardContent>
          {!selected && <p className="text-sm text-muted-foreground">Select an alert to preview and review it.</p>}
          {selected && detail.isPending && <p role="status" className="text-sm">Loading alert…</p>}
          {selected && detail.error && <p role="alert" className="text-sm text-destructive">Could not load alert: {detail.error.message}</p>}
          {selected && detail.data && <AlertDetail key={selected} alert={detail.data} title={selectedItem?.title} published={selectedItem?.published_at} />}
        </CardContent>
      </Card>
    </div>
  </div>
}
